# Releasing and rolling back

For any host. [DEPLOYMENT_CHECKLIST.md](DEPLOYMENT_CHECKLIST.md) covers the first deployment. The host's own commands
(how to start an image, where to see logs) belong here once the production host is decided.

**Status:** upgrade and rollback were drilled on a local database on 2026-12-24 (results below), never in production.

## Before a release

- [ ] CI passed on the commit, on `main`.
- [ ] Write down the version that runs now: image tag, and `python scripts/migrate.py --current`.
- [ ] Take a database backup and check that it finished.
- [ ] Read the new files in `backend/alembic/versions/`. If one drops or renames something, or changes what a column means,
      the rollback below doesn't hold: plan that release separately.
- [ ] The web app may already be ahead: Vercel publishes it on every merge to `main`.

## Release

1. Stop Beat, so no scheduled job runs on half-updated code.
2. Run `python scripts/migrate.py` once, from the **new** image. If it fails, stop here: the old version keeps running.
3. Start the new API, then the worker, then **one** Beat.
4. Within a minute, `/api/v1/health` says `healthy`. `degraded` names what is missing: `celery` is the worker, `scheduler`
   is Beat.
5. Run [`scripts/synthetic_check.py`](../scripts/synthetic_check.py) and open the dashboard as a test customer.
6. Watch errors and slow requests for 30 minutes.

`.github/workflows/deploy.yml` does only part of this: it updates one App Runner service. It doesn't run the migrations or
touch a worker or Beat.

## Roll back

Roll back when customers can't sign in, see wrong costs, or requests keep failing, and the cause isn't clear in 15 minutes.

1. Stop Beat.
2. **List the teams that customers deleted.** Versions before migration 046 don't know about deletion: while one runs, those
   teams are open to their members again and their API keys work.

   ```sql
   SELECT id, name, deleted_at FROM teams WHERE deleted_at IS NOT NULL;
   ```

   If there are any, revoke their keys before starting the old version. Restoring such a team later means making a new key.

   ```sql
   UPDATE team_api_keys SET is_active = false
   WHERE team_id IN (SELECT id FROM teams WHERE deleted_at IS NOT NULL);
   ```

3. Start the previous image for the API, worker and Beat. **Leave the database as it is**: don't run `alembic downgrade`,
   which drops the newer columns and what customers saved in them.
4. Roll the web app back too if the new one needs something the old API lacks. On Vercel, promote the earlier deployment.
5. Check health as in a release. Versions without the `scheduler` entry can't tell you about Beat: look at its log.
6. Tell affected customers, and write down what happened.

Restore the backup only if data is damaged. Everything written since the backup is lost.
[BACKUP_RESTORE_GUIDE.md](enterprise/BACKUP_RESTORE_GUIDE.md) says how.

## Drill of 2026-12-24

Local PostgreSQL 15 and Redis, API only. Old: `eb52072` (schema 039). New: `c2402ed` (schema 048) with the scheduler check.

| Step | Result |
|---|---|
| Old version, one team sends costs | Total $1,000 |
| Upgrade | Same total. The team's old API key still works |
| Old version on the new database | Sign-in, seven reads, sending costs and a new sign-up work. Totals exact, no server errors |
| A team deleted before the rollback | **Open again, and its key works** (step 2 above) |
| Upgrade again | Totals exact, also for the customer who joined during the rollback. The deleted team is closed again |

Not covered: the worker and Beat on old code, the web app, and the time it takes on a large database.
