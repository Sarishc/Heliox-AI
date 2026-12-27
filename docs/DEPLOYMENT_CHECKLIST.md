# Production deployment checklist

How to put Heliox live for real customers, in order. Replaces the older
deployment guides.

**Status:** written from the code. No production deployment has been done with
it yet, so treat every "Check" as required. Railway names are used as the
example; any host that runs Docker images, PostgreSQL and Redis works.

**Everything on one server:** [deploy/single-server](../deploy/single-server/README.md) sets up all of the below for a pilot.

## 1. What has to run

| Service | Start command (from `backend/`) | Copies | Without it |
|---|---|---|---|
| Web app (`apps/app`) | `next start`, after `next build` | 1+ | no product |
| API | `uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1 --no-proxy-headers` | 1 | nothing works |
| Worker | `celery -A app.celery_app worker --loglevel=info` | 1+ | no scheduled syncs or alerts |
| Beat (scheduler) | `celery -A app.celery_app beat --loglevel=info --schedule=/app/data/celerybeat-schedule.db` | **exactly 1** | scheduled jobs never start |
| PostgreSQL | managed, backups on | 1 | nothing works |
| Redis | managed, with a password | 1 | API refuses logins |

API, worker and beat use the same image (`backend/Dockerfile`) and the **same
environment variables**.

- **Database connections:** each API process can open up to 50. The image's
  default command starts 5 processes (250 connections), more than PostgreSQL's
  usual limit of 100. Start with `--workers 1`, as above, and raise it only
  with a higher database limit or a connection pooler.
- **Health checks:** the image's built-in check calls port 8000, which only the
  API serves. Turn it off for worker and beat.
- **Reports** are saved to local disk (`REPORT_STORAGE_PATH`). Attach a
  persistent volume or they disappear on each deploy.

## 2. Decide where the web app runs

The browser should only ever talk to the web app, which passes `/api/*` on to
the API. Login cookies are `SameSite=Lax`, so a browser calling an API on a
different site would not stay signed in.

- **Recommended: web app and API on the same host, connected privately.** The
  API needs no public address.
- **Web app on Vercel, API on a public address: avoid**, unless you pay for
  Vercel dedicated egress IPs. Without them all users look like one client, so
  one attacker failing logins can lock everyone out. See
  [CLIENT_IDENTITY.md](CLIENT_IDENTITY.md).

The rest of this page assumes the recommended setup, with the web app at
`https://app.example.com`.

## 3. Settings

### Backend: required

With `ENV=production`, the backend refuses to start if any of the others is
missing or unsafe. **If `ENV` itself is missing, it starts in development mode
with those checks off**, so check that one first.

| Variable | Value |
|---|---|
| `ENV` | `production` |
| `SECRET_KEY` | output of `openssl rand -hex 32` |
| `INTEGRATIONS_ENCRYPTION_KEY` | a Fernet key (command below). **Back it up: if it is lost, saved cloud credentials can't be read** |
| `DATABASE_URL` | from the database, not the default `postgres:postgres` login |
| `REDIS_URL` | from Redis. Use `rediss://` if it offers TLS, with no `ssl_*` options in the URL |
| `CORS_ORIGINS` | `["https://app.example.com"]` |
| `FRONTEND_URL` | `https://app.example.com` |
| `API_BASE_URL` | `https://app.example.com`, because the web app passes `/api/*` through |

```bash
python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

### Backend: needed for a real launch

| Variable | Why |
|---|---|
| `RESEND_API_KEY`, or `SMTP_HOST`, `SMTP_USERNAME` and `SMTP_PASSWORD`; and `EMAIL_FROM` | Password reset and email verification don't work without them. The sender's domain must be verified in Resend; over SMTP it is the mailbox |
| `HCAPTCHA_SECRET_KEY` | After 3 wrong passwords a CAPTCHA is required. Without this key it can't be solved, so the customer waits 15 minutes |
| `TRUSTED_PROXY_IPS` | The web app's private address or range, only if nothing untrusted shares it. Empty is safe but pools anonymous limits |
| `CSRF_PROTECTION_ENABLED` | `true`. It is **off** by default, even in production |
| `TIMEZONE` | `UTC`, unless daily summaries should follow another zone |
| `SENTRY_DSN` | Error alerts |

### Backend: optional

| Feature | Variables |
|---|---|
| Google sign-in | `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI=https://app.example.com/api/v1/auth/google/callback`. It must be the **web app's** address, and match the Google console exactly |
| Redis with a private CA | `REDIS_SSL_CA_CERTS`: path to the CA file |
| Stripe | `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_PRICE_ID_*`. Webhook URL: `https://app.example.com/api/v1/billing/webhook`. Use test mode first |
| Admin scripts | `ADMIN_API_KEY`: output of `openssl rand -hex 24` |

Leave `DEMO_MODE`, `EMAIL_DEV_OUTBOX_DIR` and `LEDGER_SHADOW_WORKER_ENABLED`
unset.

### Web app

`NEXT_PUBLIC_*` values are fixed when the app is **built**. Rebuild after
changing one.

| Variable | Value |
|---|---|
| `API_PROXY_TARGET` | the API's private address, e.g. `http://api.railway.internal:8000`. Set it for the build **and** at run time |
| `NEXT_PUBLIC_API_BASE_URL` | **leave unset**, so the browser uses the web app's own address. The console warning about it is harmless here |
| `NEXT_PUBLIC_SITE_URL` | `https://app.example.com` |
| `NEXT_PUBLIC_HCAPTCHA_SITE_KEY` | the site key that pairs with `HCAPTCHA_SECRET_KEY` |
| `TRUSTED_CLIENT_IP_HEADER` | only if your host's edge always overwrites that header (see [CLIENT_IDENTITY.md](CLIENT_IDENTITY.md)) |

## 4. Before the first deploy

- [ ] The commit you are deploying has passed CI on `main`.
- [ ] `ENV=production` is set on the API, worker **and** beat.
- [ ] Automatic deploys are off, or you accept that each merge goes live.
- [ ] Every secret is in the host's secret store, not in a file or chat.
- [ ] If the database already holds data:
  - [ ] Take a backup and **restore it somewhere else** to prove it works
        ([BACKUP_RESTORE_GUIDE.md](enterprise/BACKUP_RESTORE_GUIDE.md)).
  - [ ] Run `SHOW timezone;`. If it isn't UTC, older job times may be shifted.
        Work out the correction before customers see the data.
  - [ ] Check which connections have auto-sync on. Overdue ones sync as soon as
        beat starts, and AWS charges the connected account per request.

## 5. Deploy, in this order

1. [ ] Start PostgreSQL and Redis.
2. [ ] Apply database changes once, from the new image:

   ```bash
   python scripts/migrate.py
   ```

   Check the result with `python scripts/migrate.py --current`.
   If it fails, stop: don't start the API.
3. [ ] Start the API. Check that `/ready` on its private address reports both
       `"database": "connected"` and `"redis": "connected"`.
4. [ ] Start the worker, then one beat.
5. [ ] Build and start the web app.

## 6. Check it works

- [ ] `https://app.example.com/health` returns `{"status":"ok"}`. Any other
      body means `API_PROXY_TARGET` points at the wrong place.
- [ ] Sign up with a new email address. The verification email arrives, and its
      link opens `https://app.example.com`.
- [ ] Reload the page: you are still signed in.
- [ ] Updating from a version without session limits: everyone has to sign in
      once after this deployment. Tell your users before you start.
- [ ] Reset the password from the emailed link.
- [ ] Enter 3 wrong passwords: the CAPTCHA appears and can be solved.
- [ ] Sign in with Google, if enabled.
- [ ] Follow [QUICKSTART.md](QUICKSTART.md) to send a cost record. It shows up
      on the dashboard.
- [ ] Save a setting while signed in. A "CSRF validation failed" error means the
      CSRF cookie isn't reaching the browser.
- [ ] Connect one cloud account and run a sync. The worker's log shows it.
- [ ] Invite a second person, and confirm that a **different** customer account
      can't see any of this data.
- [ ] Beat's log shows a scheduled task within 5 minutes.
- [ ] Stripe: send a test event and see it accepted (test mode).

## 7. In the first day

- [ ] `scripts/synthetic_check.py` every five minutes, alerting a person. It also
      notices a stopped worker or scheduler, which `/health` doesn't
      ([OBSERVABILITY.md](OBSERVABILITY.md)).
- [ ] Automatic daily database backups, plus one tested restore.
- [ ] A test error shows up in Sentry.
- [ ] A spending limit on the hosting account.

## 8. If something goes wrong

Follow "Roll back" in [RELEASE_RUNBOOK.md](RELEASE_RUNBOOK.md): stop Beat, put
the previous images back, and leave the database as it is.
