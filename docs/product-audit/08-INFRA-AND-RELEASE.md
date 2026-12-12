# 08 — Infrastructure, CI and release

Commit `177ea6a`.

## CI (`.github/workflows/ci.yml`)

Nine required checks under ruleset 26575671. On `177ea6a`: **success** (run of 2026-11-04,
`gh run list --branch main`). The unit-test job runs on SQLite plus a PostgreSQL service used by
the migration and ledger tests (`HELIOX_REQUIRE_POSTGRES_TESTS=1`). The frontend job runs
`pnpm --filter app build` and the proxy unit tests. mypy is advisory (`continue-on-error: true`).

Gap: most API tests run on SQLite, which is why the PostgreSQL-only 500s (`/billing/plan`,
experiments, share links) were never caught. Move the API tests onto PostgreSQL.

## Release paths

| Path | State | Evidence |
|---|---|---|
| `deploy.yml` → AWS App Runner | BROKEN; manual and gated by the `production` environment since PR #20 | every recent run on `main` failed in 10–14 s (2026-10-28 to 2026-11-04, `gh run list --workflow deploy.yml`) |
| `helm-publish.yml` | manual and gated by `release-artifacts` | PR #20 |
| `agent-release.yml` | separate, gated | — |
| Railway | believed to host production; **no config in the repo and no access here** | whether Railway auto-deploys on a push to `main` is **unverified**, and this blocks merging PR #21 |

**Hard rule for automation:** never run, re-enable or approve a deploy or publish workflow, and
never change Railway settings.

## Operations gaps

- No documented backup/restore drill for PostgreSQL.
- No uptime monitor or on-call path in the repo (Sentry and OTel hooks exist in code).
- `FRONTEND_URL` and `API_BASE_URL` defaults are unsafe for production (HLX-001 covers
  `FRONTEND_URL`).
- The Celery worker and Beat must run for syncs, alerts and metering. The Helm chart has both;
  where Railway is concerned this is unverified.
