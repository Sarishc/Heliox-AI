# 09 — Readiness levels

Commit `177ea6a`, 2026-12-07. Each check is **PASS**, **FAIL**, **BLOCKED** (cannot be decided
without access or a decision this audit does not have) or **NOT APPLICABLE**, with evidence.
A level is reached only when every check in it and in the levels below is PASS or NOT APPLICABLE.

## Summary

| Level | Result |
|---|---|
| L1 Developer-ready | **PASS** (one caveat) |
| L2 Internal demo-ready | **FAIL** |
| L3 Private beta (design partners, no money) | **FAIL** |
| L4 Public beta / self-serve signup | **FAIL** |
| L5 Production-ready (customer data, SLAs) | **FAIL / BLOCKED** |
| L6 Commercial launch (taking money) | **FAIL / BLOCKED** |

## L1 — Developer-ready

| Check | Result | Evidence |
|---|---|---|
| Fresh clone installs and the backend suite runs | PASS | `07`: full suite on disposable PostgreSQL + Redis |
| CI green on `main` | PASS | CI success on `177ea6a` |
| Migrations have a single head and upgrade from older states | PASS | `test_migration_history.py` ran against PostgreSQL in this audit |
| Agent and CLI tests | PASS | 24/24 and 17/17 (CLI only with `-p no:asyncio`, a caveat) |
| Local run without Docker documented | FAIL (minor) | README/QUICKSTART assume Docker; the proxy defaults to port 8001 while docs say 8000 (QA #25) |

## L2 — Internal demo-ready

| Check | Result | Evidence |
|---|---|---|
| Signup → onboarding → first data visible | FAIL | F-14 |
| No invented numbers shown to real accounts | FAIL | F-22, F-23 |
| Every main page loads without a 4xx/5xx for a session user | FAIL | F-25 (`/forecast` logs the user out), F-31 share links, F-28 budget update |
| Session survives a 1-hour demo | FAIL | F-02 |

## L3 — Private beta

| Check | Result | Evidence |
|---|---|---|
| L2 | FAIL | above |
| SSO cannot be used for account takeover | FAIL | F-05 / SEC-1 (fix exists only on a local branch) |
| Production refuses unsafe URLs/secrets at boot | FAIL | F-41 (HLX-001 in progress) |
| One real cloud account connected and reconciled | BLOCKED | needs a company-owned sandbox per provider (F-17) |
| Agent verified on a real GPU node | BLOCKED | needs a GPU host (F-19) |
| Tenant isolation | PASS | F-08 |
| Multi-team users see the selected team only | FAIL | F-09 |

## L4 — Public beta

| Check | Result | Evidence |
|---|---|---|
| L3 | FAIL | above |
| Email verification and reset deliver in production | BLOCKED | needs a Resend domain and access; F-04 |
| RBAC matrix test covers every mutating endpoint | FAIL | F-11 |
| API tests on PostgreSQL, not only SQLite | FAIL | `08` |
| Abuse controls (rate limit, lockout) | PASS | `03` |
| Privacy policy and terms published | BLOCKED | business task |

## L5 — Production-ready

| Check | Result | Evidence |
|---|---|---|
| L4 | FAIL | above |
| Repeatable, approved deploy with rollback | FAIL | `deploy.yml` never succeeded; Railway path unverified (F-42) |
| Backups and a tested restore | BLOCKED | no access to the production database |
| Monitoring and alerting on the API, worker and Beat | BLOCKED | no access to Sentry or Railway |
| Integration encryption key stored durably in production | BLOCKED | the code enforces it; the secret store cannot be inspected here |
| Session revocation on reset or deactivation | FAIL | F-03, F-10 |

## L6 — Commercial launch

| Check | Result | Evidence |
|---|---|---|
| L5 | FAIL | above |
| Stripe test-mode flow re-verified on `main` | FAIL | F-32 (`/billing/plan` 500 on PostgreSQL) |
| Pricing unit decided and metering on | BLOCKED | owner decision (F-33) |
| Live Stripe keys, tax and invoicing | NOT APPLICABLE until the above pass | — |
| DPA / security questionnaire answers | BLOCKED | business task |
