# 01 — Architecture (as built)

Audit date: 2026-12-07. Audited commit: `origin/main` = `177ea6a897c2265a5d055956bc32df74354da807`
(verified with `git rev-parse origin/main` at the start of the audit). Everything below was read
from code at that commit, not from older docs. The ~68 root-level `*.md` status files (and
`ARCHITECTURE.md`) are historical and several contradict the code; trust this file over them.

## Components

| Component | Path | Tech | Runs as |
|---|---|---|---|
| API | `backend/app` | FastAPI 0.141, SQLAlchemy 2.0, Pydantic v2, PyJWT | `uvicorn app.main:app` (`backend/Procfile`, one process, `--no-proxy-headers`) |
| Database | `backend/alembic/versions` (001–038) | PostgreSQL 15 | single head after the 036 merge; 038 adds the shadow cost-source ledger |
| Cache / broker | — | Redis 7 | rate limiting (fails closed → 503), token blacklist, Celery broker, assistant cache |
| Worker | `backend/app/celery_app.py`, `app/tasks/*` | Celery 5 | `worker` service in `docker-compose.yml` |
| Scheduler | same | Celery Beat | 12 periodic jobs: Slack daily/weekly summaries, burn-rate, idle spend, anomalies, budget guardrails, rollups, integration syncs (every 5 min), usage rollups, seat snapshots, Stripe metering export, cleanup |
| Shadow ledger worker | `app/tasks/ledger_shadow_tasks.py` | Celery | registered **only** when `LEDGER_SHADOW_WORKER_ENABLED`; never in Beat |
| Web app | `apps/app` | Next.js 16.4.3, React 19.2 | browser → `app/api/[...path]/route.ts` → `lib/api-proxy.ts` (streaming, SSE-aware proxy) → API (`API_PROXY_TARGET`) |
| GPU agent | `agent/heliox_agent.py` | Python + NVML | DaemonSet (`charts/heliox/templates/agent/daemonset.yaml`) posting busy + allocated GPU-hours to `POST /api/v1/ingest/usage` with an ingest-only key |
| CLI | `cli/heliox_cli` | Python (`heliox-cli`) | developer laptop |
| SDK | `sdk/heliox_sdk.py` | one 1.2 KB file | no tests |
| Helm chart | `charts/heliox` | api, worker, beat, migrations job, redis, agent | publish is manual and needs `release-artifacts` environment approval |
| AWS scripts | `aws/setup/00–06*.sh`, `aws/codebuild` | App Runner, RDS, ElastiCache, SSM | `deploy.yml` (manual + `production` approval) has **never succeeded**: the last 6 runs on `main` failed in 10–14 s |
| Terraform | `terraform/` | modules + environments | not wired to any workflow |

## Request path (`backend/app/main.py`)

Middleware added in this order: SecurityHeaders → CSRF → TenantContext → RateLimit → CORS →
EntitlementCheck → DemoMode (only when `DEMO_MODE`) → request logging. Routers are mounted at
`/api/v1` (166 route handlers in 37 route modules, `backend/app/api/__init__.py`), plus
`/share/{token}`, `/health`, `/ready`, `/health/db` and `/metrics`. Demo routes are mounted only
when `ENV=dev` or `DEMO_MODE=True`.

Every `/api/v1/...` path the frontend calls has a matching backend route (checked by script:
frontend string literals vs. router decorators); the only exception is `/demo/status`, which is
mounted only in dev/demo mode.

## Identity and tenancy model

- **Users**, **teams**, **memberships** (`team_members`, roles OWNER / ADMIN / VIEWER; `MEMBER` is
  an alias of VIEWER).
- **Session**: HS256 JWT, `sub` = email, 30-minute expiry (`app/auth/security.py:20`), in an
  httpOnly cookie with a 7-day max-age and no refresh. A second constant in
  `app/core/security.py:24` says 7 days: two sources of truth.
- **Team API keys**: hashed, scope `full` or `ingest`, optional expiry.
- **Team resolution** (`app/auth/team_resolution.py`): `X-API-Key` first, else session →
  `TeamMember ... .first()` with no ordering, so a user in several teams gets an arbitrary one.
  This path does not check `user.is_active`. Some endpoints use `get_team_api_key_optional`
  (API key only), which rejects sessions.
- **Platform admin**: `ADMIN_API_KEY` header and `app/auth/platform_admin.py`.
- **SSO**: Google OAuth (`auth_oauth.py`; OAuth state kept in a per-process dict) and SAML
  (`auth_saml.py`; per-team config). Auth0 exists only on unmerged branches (draft PR #21).

## Data model (cost path)

`cost_snapshots` (daily cost per provider/service/GPU type) ← `/ingest/cost`, CSV import,
integration syncs · `usage` (busy + allocated GPU-hours) ← `/ingest/usage` and the agent ·
`jobs` (tenant-scoped IDs since migration 037) · `integration_connections` (Fernet-encrypted
config) · `cost_source_*` ledger tables (migration 038, shadow-only) · `budgets`,
`alert_settings`, `reports`, `recommendation_actions`, `stripe_meter_exports`, `audit_logs`.

## Unmerged work that changes this picture

None of the following is on `main`. "Local" means the branch exists only in the developer's
checkout, not on `origin`.

| Branch | Head | Scope |
|---|---|---|
| `feat/auth0-sign-in-integration` | `780da8b` | draft PR #21: Auth0 backend foundation |
| `feat/auth0-frontend-login` | `6c8ef95` | local: Auth0 frontend, plus `dbb6822` |
| `security/login-open-redirect` | `dbb6822` | local: frontend post-login redirect validation |
| `security/google-sso-hardening` | `ce6d985` | local, 5 commits, +2955/−199: verified email, Redis-backed state, redirect lock-down, Sentry redaction |
| `fix/full-product-pass` | `38fc506` | local, 69 files: ~30 product bugs fixed, wrong-tenant sweep, `QA/FEATURE_MATRIX.md` |
| PR #22, PR #23 | — | README intro; Debian base-image security updates |
