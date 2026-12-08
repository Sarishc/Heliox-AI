# 02 — Feature matrix (state of `main` at `177ea6a`)

## How to read this

Status values (strict):

- **WORKING**: exercised in this audit or in CI on `177ea6a` and behaved correctly.
- **PARTIALLY WORKING**: the main path works; named sub-paths are broken or missing.
- **BROKEN**: the path a user would take fails today on `main`.
- **NOT IMPLEMENTED**: no code path exists.
- **UNVERIFIED**: code exists but nobody has exercised it against a real dependency. Never read
  this as "working".

Evidence sources, in order of strength:

- **[T]**: backend test suite run in this audit on `177ea6a` with disposable PostgreSQL 15 and
  Redis (see `07-TESTING-AND-QUALITY.md` for the command and result).
- **[C]**: code read at `177ea6a`; the file and line are given.
- **[CI]**: GitHub Actions CI run on `177ea6a` (success, 2026-11-04).
- **[QA]**: live-stack QA pass of 2026-11-12 on `177ea6a`, recorded in `QA/FINDINGS.md` and
  `QA/FEATURE_MATRIX.md` on the **local, unmerged** branch `fix/full-product-pass`. Those findings
  describe `main`; the fixes they mention are **not** on `main`.

Severity: **S1** blocks launch or is a security hole · **S2** wrong numbers or a dead-end for a
paying user · **S3** half-built or unreachable · **S4** hygiene.

## Matrix

| ID | Feature | Status | Sev | Evidence | Root cause | Required work | Acceptance criteria |
|---|---|---|---|---|---|---|---|
| F-01 | Signup / login / logout (password) | WORKING | — | [QA] signup, login, logout with old token rejected (cookie and bearer); [T] `test_auth_*`, `test_login_protection` | — | — | — |
| F-02 | Session lifetime | BROKEN | S1 | [C] `app/auth/security.py:20` JWT 30 min; cookie max-age 7 days; no refresh. [QA] FINDINGS #3: users thrown to login mid-work | expiry and cookie disagree; no refresh | sliding refresh or longer-lived session with server-side revocation (owner decision pending) | an active user is not logged out within an 8-hour working session; an idle session ends at the configured idle timeout; a test covers both |
| F-03 | Password reset revokes sessions | BROKEN | S2 | [QA] FINDINGS #31: pre-reset session still works | no per-user token version | add `token_version` (or `password_changed_at`) checked on every token | after a reset, a token issued before it returns 401 (test) |
| F-04 | Email verification / reset delivery | PARTIALLY WORKING | S2 | [QA] 503 without `RESEND_API_KEY`; unverified users can log in | Resend-only transport, no dev sink on `main` | dev outbox (exists on `fix/full-product-pass` `d7ff41d`); decide whether verification is required to log in | locally, a reset and a verification mail are retrievable and complete end to end |
| F-05 | Google SSO | BROKEN (security) | S1 | [C] `app/auth/oauth_google.py:389-421` links any existing user by email and adds them to the team as VIEWER, without checking `verified_email`; `:211-217` allows any domain unless enforcement is on; `auth_oauth.py:86` takes `redirect_uri` from the request body (open redirect); `:224` puts the exception text in the redirect URL; `oauth_google.py:30` keeps state in a per-process dict | identity linking trusts an unverified provider email; redirect target is client-controlled; state is not shared across processes | land `security/google-sso-hardening` (local, `ce6d985`) after independent review, or disable Google SSO until then | an unverified Google email cannot sign in as an existing user; a foreign `redirect_uri` is ignored; state survives a second process; tests for each |
| F-06 | SAML SSO | UNVERIFIED | S2 | [T] `test_saml_sso.py` (mocked); no IdP exercised | — | run against a mock IdP (e.g. a SAML test IdP container) | login through the IdP lands in the right team; a wrong-audience assertion is refused |
| F-07 | Auth0 sign-in | NOT IMPLEMENTED on `main` | S2 | draft PR #21 (`780da8b`), frontend on local branch | in progress | finish review and Railway-deploy question first | per PR #21 |
| F-08 | Tenant isolation | WORKING (within single-team users) | — | [T] `test_tenant_isolation*.py`, `test_team_scoping.py`; [QA] 15 cross-tenant calls refused | — | keep the 100+-operation wrong-tenant sweep from `fix/full-product-pass` | sweep runs in CI |
| F-09 | Multi-team users | BROKEN | S2 | [C] `app/auth/team_resolution.py` `TeamMember ... .first()` with no ordering or selection | no active-team concept | an explicit active team (header or cookie), validated against membership | a user in teams A and B sees A's data when A is selected and B's when B is selected, never mixed (test) |
| F-10 | Disabled users | PARTIALLY WORKING | S2 | [C] `get_current_active_user` checks `is_active`; `verify_team_api_key_or_session` (35 call sites) does not; no deactivation endpoint exists; team API keys created by a user are not revoked with them | inconsistent dependency use | check `is_active` in every session path; decide key ownership on deactivation | a deactivated user gets 401 on every team endpoint (test) |
| F-11 | RBAC (owner/admin/viewer) | PARTIALLY WORKING | S2 | [T] `test_rbac.py`; [QA] viewer-vs-admin matrix not written; `/admin/demo/status` was open (fixed only on local branch) | no full matrix test | write the role × endpoint matrix test | every mutating team endpoint refuses VIEWER (generated test) |
| F-12 | Invites | WORKING (API) | — | [T] `test_invites.py`; [QA] accept exercised via the seed | — | UI check | — |
| F-13 | Team API keys (scopes, expiry, free-tier limit) | WORKING | — | [T] `test_ingest_scoped_keys.py`, `test_api_key_*`; [QA] free plan limited to one ingest key | — | — | — |
| F-14 | Onboarding → first data | BROKEN | S1 | [QA] FINDINGS #1: `/onboarding/welcome` makes a second team and puts the key there; the session reads the first team; `has_api_key` stays false | signup auto-creates a team; onboarding assumes none | fix exists on local branch (`120af4c`) | new user → key → ingest → dashboard shows the data (e2e) |
| F-15 | Cost ingestion API (`/ingest/cost`, `/ingest/usage`) | WORKING | — | [QA] idempotent re-post (0 inserted, 30 updated); [T] ingestion tests | — | — | — |
| F-16 | CSV import | UNVERIFIED | S3 | admin key only (`/admin/import/cost/csv`); no UI | — | expose to team admins or document it as an operator tool | — |
| F-17 | Cloud integrations (AWS CE / GCP BigQuery / Azure CM) | UNVERIFIED (real) / PARTIALLY WORKING (mocked) | S1 for launch | [T] `test_cloud_integrations_e2e.py` (mocked SDKs); `docs/DEEP_AUDIT.md` CLOUD-01–04 untestable; [QA] Azure parser skipped every row (#26, fixed only on local branch); cost stored by service, not GPU type (#32); sync needs a Celery worker (#33) | no sandbox credentials; parser bug; model mismatch | sandbox account per provider; land Azure fix; route through the cost ledger | a sandbox connect → sync → disconnect produces totals equal to the provider console for one month |
| F-18 | Integration credential encryption | WORKING (code) | — | [C] `config.py:340-353` refuses to start production/staging without `INTEGRATIONS_ENCRYPTION_KEY`; dev generates a throw-away key | — | confirm the key exists in the production secret store (needs Railway access) | — |
| F-19 | GPU agent | PARTIALLY WORKING | S2 | 24/24 agent tests pass (this audit); live NVML host never exercised | no GPU host | run on one real GPU node | a node's busy/allocated hours match `nvidia-smi` sampling within 5% over 1 h |
| F-20 | GPU cost attribution / idle waste | WORKING (maths) | S2 caveat | [QA] $33,000 spend and $19,250 idle waste reproduced by hand; [T] `test_gpu_cost_attribution.py`, `test_cost_attribution.py`. Caveat (#11): a job takes all of a day's spend for its GPU type and one GPU per job is assumed | attribution rule | owner decision on hours-based attribution | documented rule matches the UI's explanation |
| F-21 | Spend dashboard / KPIs | PARTIALLY WORKING | S2 | [QA] totals correct; `/costs/top-teams` always empty (#36); top-models utilisation invented from cost share (#10, fixed only locally) | — | land fixes | — |
| F-22 | Analytics page | BROKEN | S2 | [C] `apps/app/app/analytics/page.tsx` uses `mockData` ("$48,250", "156 resources") for every user | placeholder never replaced | fix on local branch `e8e7bb9` | a new empty account sees zeros or an empty state, never invented numbers |
| F-23 | "Demo Team" label | BROKEN | S3 | [C] `components/layout/Topbar.tsx:21` default `teamName = "Demo Team"` | default prop | pass the real team name | top bar shows the team from `/me` |
| F-24 | Spend forecast (`/forecast/*`) | PARTIALLY WORKING | S2 | [QA] 30 days → forecast; 0 days → clean 400; 3 days untested. LightGBM silently falls back without `libomp` but reports `lightgbm` (#34) | — | report the method actually used | response `model` field equals the model that ran (test) |
| F-25 | Capacity forecast (`/schedule/forecast`) | BROKEN | S1 | [C] `api/routes/schedule.py:28` uses `get_team_api_key_optional` (API key only); [QA] opening `/forecast` logs the user out | wrong dependency | use `verify_team_api_key_or_session` (done on local branch `d66d3dd`) | a session user gets 200 (test) |
| F-26 | Runway (`/finance/runway`) | PARTIALLY WORKING | S3 | [QA] 400 without a budget | — | empty state in UI | — |
| F-27 | Anomaly detection | BROKEN | S2 | [QA] #8: a planted 4× day was not reported (fixed only on local branch `3680103`) | detector thresholds | land fix | planted spike detected (test) |
| F-28 | Budgets / guardrails | PARTIALLY WORKING | S2 | [QA] #9/#30: scoped budgets mispriced (fixed locally `2c3df4c`); `PUT /teams/{id}/budget` → 500: [C] `api/routes/teams.py` passes a dict to `crud_team.update`, which calls `obj_in.model_dump()` (`crud/base.py:89`) | — | land fixes | — |
| F-29 | Alerts: Slack / email | UNVERIFIED (delivery) | S2 | [QA] save + masked read pass; delivery never tested; `POST /alerts/email` 422 handler crashes → 500 (#4) | — | local sink; fix handler | an over-budget event produces one Slack message and one email in a local sink |
| F-30 | Recommendations / optimizer / ROI | PARTIALLY WORKING | S3 | [QA] idle-GPU recommendation with correct savings; apply/dismiss untested; maths not hand-checked | — | hand-check | — |
| F-31 | Reports (PDF/CSV) and share links | PARTIALLY WORKING | S2 | [QA] generation and download pass; every valid `/share/{token}` → 500 (naive vs aware datetime, #4); no revoke | — | fix exists locally (`f834341`); add revoke | valid link 200, expired 404, revoked 404 (tests) |
| F-32 | Billing: plans/checkout/portal/webhook (Stripe test mode) | PARTIALLY WORKING | S1 for revenue | `docs/DEEP_AUDIT.md` PAY-01–07 PASS in July on another branch; [QA] `GET /billing/plan` → 500 on Postgres (`status != 'deleted'` not in the enum, `api/routes/billing.py:355`) | enum mismatch | fix exists locally (`085da4c`); re-run the Stripe test-mode flow on `main` | test-mode checkout → webhook → plan changes, on `main` |
| F-33 | Usage metering → Stripe meters | UNVERIFIED | S2 | Beat task `export_stripe_metering`; meter names empty by default = skipped | — | decide pricing model first | — |
| F-34 | Shadow cost ledger (Steps 6D–6F) | WORKING (shadow, off by default) | — | [T] `test_ledger_shadow_*_postgres.py` on PostgreSQL; [C] worker only when `LEDGER_SHADOW_WORKER_ENABLED`, never in Beat | — | Step 6G only with explicit approval | — |
| F-35 | Real-time events (SSE) | PARTIALLY WORKING | S3 | [T] `test_sse_lifecycle.py`; PR #13 restored streaming; content not checked live | — | — | — |
| F-36 | Assistant (`/assistant/query`) | BROKEN | S3 | [C] `api/routes/assistant.py` API-key only; rule-based router with five intents, no LLM; returns `str(exc)` on 500; no UI | prototype | either remove from the product surface or build properly (post-launch) | — |
| F-37 | Jobs, inference, experiments, usage, digest | PARTIALLY WORKING (API only) | S3 | [QA] #13: no UI; experiments create → 500 on Postgres (#27) | — | post-launch | — |
| F-38 | CLI | UNVERIFIED (live) | S3 | 17/17 tests pass with `-p no:asyncio` (this audit); never run against a live API | — | smoke test against staging | — |
| F-39 | SDK | UNVERIFIED | S3 | no tests | — | test or remove | — |
| F-40 | `/me` for anonymous callers | BROKEN | S3 | [QA] #20: 200 with an empty team instead of 401 | — | 401 | test |
| F-41 | Production config guard for `FRONTEND_URL` | BROKEN | S1 | [C] `core/config.py:180` default `http://localhost:3000`; the production validator (`:314-357`) does not check it; used for reset/verify/invite links and SSO redirects (`auth.py:123,363,473`, `teams.py:474`, `auth_saml.py:103,122`) | missing validation | refuse to start in production with a localhost or non-HTTPS `FRONTEND_URL` (**HLX-001**) | `Settings(ENV="production", FRONTEND_URL=<localhost>)` raises; a valid HTTPS URL passes (tests) |
| F-42 | Production deploy path | BROKEN | S1 | `deploy.yml` failed on every recent `main` run (10–14 s); Railway is believed to host production, but there is no Railway config or access here | unfinished AWS path; unknown Railway wiring | owner confirms where production runs and how it deploys | a documented, approved, repeatable deploy with a rollback |
