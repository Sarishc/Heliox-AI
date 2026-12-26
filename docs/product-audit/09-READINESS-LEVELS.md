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


---

# Re-run 2026-12-18 (HLX-063)

Commit `eb52072` (`main`). The tables above are the 2026-12-07 baseline and are kept as written.
This section re-decides each check with fresh evidence. Evidence kinds:

- **RAN** — this run executed it. Backend suite on `eb52072` against disposable PostgreSQL 16
  (UTC) and Redis, Python 3.11, CI variables from `CLAUDE.md`: **1511 passed, 6 skipped, 0 failed**
  (212 s). Required checks on `eb52072` (read via the check-runs API): Build Docker Image, Dependency Scan,
  E2E Golden Path, Frontend Build, GPU Agent, Integration Tests, Lint, Quickstart Doc Test, Security
  Scan, Type Check, Unit Tests — all `success`.
- **MERGED** — the fix is on `main` through the PR named in `STEP-REGISTRY.json` (status `done`), with
  its own tests, which the suite above ran. This run did not re-exercise the behaviour by hand.
- **NOT RE-CHECKED** — no new evidence; the baseline result stands.

Nothing here is verified in production: no step is recorded as `deployed`.

## Summary

| Level | 2026-12-07 | 2026-12-18 |
|---|---|---|
| L1 Developer-ready | PASS (one caveat) | **PASS** (caveat NOT RE-CHECKED) |
| L2 Internal demo-ready | FAIL | **PASS on code** (all four checks MERGED; not hand-verified against a running app; L3–L5 rows that moved to PASS or PARTIAL are listed below, the level stays FAIL/BLOCKED because of the other rows) |
| L3 Private beta | FAIL | **FAIL / BLOCKED** (real cloud account and GPU node still need access) |
| L4 Public beta | FAIL | **FAIL / BLOCKED** (email delivery and policies) |
| L5 Production-ready | FAIL / BLOCKED | **FAIL / BLOCKED** (deploy, backups, monitoring) |
| L6 Commercial launch | FAIL / BLOCKED | **FAIL / BLOCKED** (Stripe re-run, pricing unit, DPA) |

## Checks that changed

| Level | Check | Was | Now | Evidence |
|---|---|---|---|---|
| L1 | Fresh clone installs and the backend suite runs; agent and CLI tests | PASS | PASS (suite) | RAN: backend suite 1511 passed on a fresh venv from requirements.txt. Agent/CLI tests not re-run here; CLI asyncio caveat fixed by HLX-044 (#100, MERGED) |
| L1 | Local run without Docker documented | FAIL (minor) | NOT RE-CHECKED | — |
| L1 | CI green on `main` | PASS | PASS | RAN: 11 checks `success` on `eb52072` |
| L1 | Migrations single head | PASS | PASS | RAN: migration tests are in the 1511-pass suite, PostgreSQL |
| L2 | Signup → onboarding → first data | FAIL | PASS | MERGED: HLX-010 (#28), HLX-049 golden-path e2e (#53); `E2E Golden Path` check `success` on `eb52072` |
| L2 | No invented numbers for real accounts | FAIL | PASS | MERGED: HLX-012, HLX-013 (#30), HLX-060 (#87), HLX-077 (#74) |
| L2 | Every main page loads without 4xx/5xx | FAIL | PASS (code) | MERGED: HLX-005 (#27), HLX-006/007/008 (#26; 007 is the share-link 500), HLX-077 (#74) |
| L2 | Session survives a 1-hour demo | FAIL | PASS (code) | MERGED: HLX-019 (#90): active users stay signed in; an hour idle, or 12 hours after sign-in, ends the session (a demo with a long pause would be signed out) |
| L3 | SSO cannot be used for account takeover | FAIL | PASS (code), partial | MERGED: HLX-004 (#29, the F-05 hardening port), HLX-118 (#79, SAML applies to one team). HLX-124 (#88) is a sign-in redirect guard. Not covered: HLX-122 (session limited to one team, SAML for two-team members) is `todo`. Each F-05 sub-check was not re-run by hand |
| L3 | Production refuses unsafe URLs/secrets at boot | FAIL | PASS (code: refuses when ENV=production; no deployment checked) | MERGED: HLX-001 (#25), HLX-002 (#36), HLX-120 (#80) |
| L3 | Multi-team users see the selected team only | FAIL | PASS (code), explicit-selection path only | MERGED: HLX-022 (#42, `6d135c5`). HLX-122 (a session reaches only the team it was opened for) is still `todo` |
| L3 | One real cloud account connected and reconciled | BLOCKED | BLOCKED | HLX-039/040/041 need company-owned sandboxes |
| L3 | Agent verified on a real GPU node | BLOCKED | BLOCKED | HLX-042 needs a GPU host |
| L4 | RBAC matrix covers every mutating endpoint | FAIL | PASS | MERGED: HLX-024 (#45) |
| L4 | API tests on PostgreSQL | FAIL | PASS | RAN: suite above ran on PostgreSQL; CI runs it (HLX-016, #39) |
| L4 | Email verification and reset deliver in production | BLOCKED | BLOCKED | Local outbox exists (HLX-031, #50); production delivery needs a Resend domain |
| L4 | Privacy policy and terms published | BLOCKED | BLOCKED | HLX-062, owner decision |
| L5 | Repeatable, approved deploy with rollback | FAIL | FAIL | HLX-003/046 blocked on owner; no deploy run by this automation |
| L5 | Backups and a tested restore | BLOCKED | BLOCKED | HLX-047 blocked |
| L5 | Monitoring and alerting | BLOCKED | BLOCKED | HLX-048 blocked |
| L5 | Session revocation on reset or deactivation | FAIL | PARTIAL (code) | MERGED: HLX-020 (#90, reset revokes sessions), HLX-021 (#35, is_active checked in session paths). Not covered: F-10's open points (no deactivation endpoint; API keys of a deactivated user, HLX-023 owner decision) |
| L6 | Stripe test-mode flow re-verified on `main` | FAIL | FAIL | `/billing/plan` fix merged (HLX-009, #26); the test-mode run itself (HLX-033) is blocked: this sandbox cannot reach `api.stripe.com` (HTTP 403 from the agent proxy) |
| L6 | Pricing unit decided, metering on | BLOCKED | BLOCKED | HLX-061, owner decision |
| L6 | DPA / security questionnaire | BLOCKED | BLOCKED | HLX-062 |

Unchanged rows (tenant isolation, abuse controls, encryption-key storage) keep their baseline results;
the tenant-isolation sweep is now also a CI test (HLX-025, #44).

## What blocks each level now

- **L3:** a company-owned cloud sandbox per provider and a GPU host (owner access).
- **L4:** a Resend sending domain; published terms and privacy policy.
- **L5:** where production runs (HLX-003), then the deploy/rollback runbook, a restore drill and
  monitoring (HLX-046–048, HLX-058).
- **L6:** Stripe test-mode re-run (needs network access to Stripe), the pricing unit, the DPA.

Open PRs not yet merged and therefore not counted above: #109 (HLX-051), #110 (HLX-057).

# Re-run 2026-12-24 (HLX-063)

Commit `c2402ed` (`main`, after PRs #110–#117 and #119–#125). Same evidence kinds as above. What this run executed:

- **CI on `c2402ed`:** all 13 checks `success`. Its Unit Tests job ran the backend suite on PostgreSQL: 1896 passed, 1 skipped.
- **Browser suite against a production build** of the web app, the real API, PostgreSQL 15 (schema 048) and Redis, no Celery
  worker: 97 passed, 5 skipped (`sse-stream.spec.ts`, which needs `E2E_REDIS_URL`), no HTTP 500 in the API log. CI runs only
  4 of these spec files.
- **Agent tests:** 24 passed. **CLI tests:** 9 passed.
- **Backup and restore** of that database into a new one: all 58 tables identical by row count and content hash.

Nothing here is verified in production.

## Summary

| Level | 2026-12-18 | 2026-12-24 |
|---|---|---|
| L1 Developer-ready | PASS | **PASS** (the guide without Docker needs a one-line fix, below) |
| L2 Internal demo-ready | PASS on code | **PASS**, now against a running app (the one-hour session is still by its tests only) |
| L3 Private beta | FAIL / BLOCKED | **FAIL / BLOCKED** (cloud sandbox and GPU node) |
| L4 Public beta | FAIL / BLOCKED | **FAIL / BLOCKED** (email delivery, terms and privacy policy) |
| L5 Production-ready | FAIL / BLOCKED | **FAIL / BLOCKED** (deploy and rollback, production backups, monitoring) |
| L6 Commercial launch | FAIL / BLOCKED | **FAIL / BLOCKED** (Stripe re-run, pricing unit, DPA) |

## Checks that changed

| Level | Check | Was | Now | Evidence |
|---|---|---|---|---|
| L1 | Agent and CLI tests | not re-run | PASS | RAN: 24 and 9 passed |
| L1 | Local run without Docker documented | NOT RE-CHECKED | PASS with a fault | `docs/STARTUP_HANDOVER.md` covers it, but starts the API on 8000 while the web app looks on 8001 unless `API_PROXY_TARGET` is set. Fixed in #128 (open) |
| L2 | Every main page loads without 4xx/5xx | PASS (code) | PASS | RAN: `route-coverage.spec.ts` opens every page, empty and with demo data |
| L2 | Signup → onboarding → first data | PASS | PASS | RAN: `golden-path.spec.ts` |
| L3 | SSO cannot be used for account takeover | PASS (code), partial | PASS (code) | MERGED: HLX-122 (#111), one-team sessions. No sign-in through a real identity provider was made |
| L3 | Multi-team users see the selected team only | PASS (code), partial | PASS | MERGED: HLX-122 (#111). RAN: `team-switcher.spec.ts` |
| L5 | Backups and a tested restore | BLOCKED | PARTIAL | RAN on a local test database. The production drill is the owner's |
| L5 | Session revocation on reset or deactivation | PARTIAL | PARTIAL | MERGED: HLX-023 (#116), keys belong to the team and are flagged when their maker leaves. Disabling an account ends its sessions, but the product has no way to disable one |

## Found in this run

1. **Marking notifications as read ignores CSRF protection.** The bell sent no CSRF token, so with
   `CSRF_PROTECTION_ENABLED=true`, as the deployment checklist asks, the server refuses it and the bell doesn't say so.
2. **The security whitepaper claimed controls that don't exist** (certificate pinning) or that depend on settings and hosting
   (CSRF on, encryption at rest). It must not go to a customer in that form.
3. **The backup guide restored over the live database** and checked a hard-coded address.
4. **CI runs 4 of the browser spec files.** The rest only run by hand.

Items 1–4 and the guide in L1 are fixed in #128, which is open, so they are not counted above. With #128 and
`CSRF_PROTECTION_ENABLED=true`, the browser suite gave 97 passed and 1 failed, because `metric-help.spec.ts` called the API
without the token. It is fixed and passes. The 5 `sse-stream.spec.ts` tests pass with `E2E_REDIS_URL` set.

## What blocks each level now

- **L3:** a company-owned cloud sandbox per provider and a GPU host.
- **L4:** a Resend sending domain; published terms and privacy policy.
- **L5:** where production runs (HLX-003), then the deploy and rollback runbook, a production restore drill and monitoring.
- **L6:** a Stripe test-mode re-run, the pricing unit, the DPA.

Every one of these needs the owner. PRs #126, #127 and #128 are open and not counted.

## Added 2026-12-25

Two more gaps, fixed in open PRs and not counted above:

- **A stopped scheduler went unnoticed.** The health check covered the worker but not Celery Beat, which starts every sync,
  alert and report. Fixed in #130, with a release and rollback runbook that was drilled locally.
- **No way to disable an account** (F-10), although the incident plan relies on it. Fixed in #131.
