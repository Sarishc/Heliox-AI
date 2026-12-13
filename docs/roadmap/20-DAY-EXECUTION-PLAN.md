# 20-day execution plan

Generated from `STEP-REGISTRY.json`, the source of truth. Edit the registry, not this table.
About 3–4 steps per day. Automation skips a **blocked** step, reports its reason, and takes
the next unblocked step by priority, then by day.

## Day 1

| Step | P | Title | Status | Blocked on / owner decision |
|---|---|---|---|---|
| HLX-001 | P0 | Refuse to start in production when FRONTEND_URL is localhost or not HTTPS | in_review (PR #25) |  |
| HLX-002 | P1 | Apply the same production guard to API_BASE_URL (SAML ACS URL / SP entity ID) | in_review (PR #36, stacked on #25; CI #37) | Deploy: set API_BASE_URL first |
| HLX-003 | P0 | Record where production runs and whether Railway auto-deploys from main | blocked | Needs Railway access or an owner statement |
| HLX-004 | P0 | Open a reviewed PR for security/google-sso-hardening (verified email, no open auto-join, redirect lock-down, Redis state) | in_review (PR #29) |  |

## Day 2

| Step | P | Title | Status | Blocked on / owner decision |
|---|---|---|---|---|
| HLX-005 | P0 | Accept sessions on /schedule/forecast and /assistant/query (stop the /forecast logout) | in_review (PR #27) |  |
| HLX-006 | P1 | Fix PUT /teams/{id}/budget 500 (dict passed to crud.update) | in_review (PR #26) |  |
| HLX-007 | P1 | Fix /share/{token} 500 (naive vs aware datetime) | in_review (PR #26) |  |
| HLX-008 | P1 | Make the 422 handler serialise custom-validator errors (no 500) | in_review (PR #26) |  |

## Day 3

| Step | P | Title | Status | Blocked on / owner decision |
|---|---|---|---|---|
| HLX-009 | P0 | Fix GET /billing/plan 500 on PostgreSQL (status 'deleted' not in enum) | in_review (PR #26) |  |
| HLX-010 | P0 | Onboarding puts the API key in the user's existing team (no orphan team) | in_review (PR #28) |  |
| HLX-011 | P1 | Store and return UTC timestamps regardless of server time zone | in_review (PR #26) |  |

## Day 4

| Step | P | Title | Status | Blocked on / owner decision |
|---|---|---|---|---|
| HLX-012 | P1 | Replace Analytics page mock data with live data and empty states | in_review (PR #30) |  |
| HLX-013 | P2 | Top bar shows the real team name, not 'Demo Team' | in_review (PR #30) |  |
| HLX-014 | P2 | GET /me returns 401 to anonymous callers | todo |  |
| HLX-015 | P2 | Assistant stops returning raw exception text | todo |  |

## Day 5

| Step | P | Title | Status | Blocked on / owner decision |
|---|---|---|---|---|
| HLX-016 | P1 | Run the API test suite on PostgreSQL in CI (not only SQLite) | done (merged #39, 412e950) | Found and fixed a production 500 on share links |
| HLX-017 | P2 | Migration 039: DB defaults for experiment and business-metric timestamps | todo |  |
| HLX-018 | P1 | Anomaly detector reports a planted 4x spike | in_review (PR #38) |  |

## Day 6

| Step | P | Title | Status | Blocked on / owner decision |
|---|---|---|---|---|
| HLX-019 | P0 | Decide and implement the session model (sliding refresh vs longer session) | blocked | Needs owner decision |
| HLX-020 | P1 | Revoke existing sessions on password reset (token version) | todo |  |
| HLX-021 | P1 | Check is_active in every session team-resolution path | in_review (PR #35) |  |

## Day 7

| Step | P | Title | Status | Blocked on / owner decision |
|---|---|---|---|---|
| HLX-022 | P1 | Explicit active-team selection for multi-team users | in_review | #42 |
| HLX-023 | P2 | Define the API-key lifecycle when a member is removed or disabled | blocked | Needs owner decision |
| HLX-024 | P1 | RBAC matrix test: every mutating team endpoint refuses VIEWER | in_review | #45 |

## Day 8

| Step | P | Title | Status | Blocked on / owner decision |
|---|---|---|---|---|
| HLX-025 | P1 | Add the wrong-tenant sweep over all operations to CI | in_review | #44 |
| HLX-026 | P1 | Price scoped budgets by GPU type | in_review | #48 |
| HLX-027 | P2 | Forecast response reports the model that actually ran | todo |  |
| HLX-028 | P2 | Fix /costs/top-teams always empty | todo |  |

## Day 9

| Step | P | Title | Status | Blocked on / owner decision |
|---|---|---|---|---|
| HLX-029 | P1 | Azure parser reads cost/date/currency columns by name | in_review | #49 |
| HLX-030 | P2 | Show sync state when no worker picks up a queued sync | todo |  |
| HLX-031 | P1 | Dev mail outbox so verification and reset can be tested locally | in_review | #50 |
| HLX-032 | P2 | Decide whether unverified users may log in | blocked | Needs owner decision |

## Day 10

| Step | P | Title | Status | Blocked on / owner decision |
|---|---|---|---|---|
| HLX-033 | P0 | Re-run Stripe test-mode checkout/webhook/portal on current main | blocked | Needs a Stripe test-mode account and CLI on this machine |
| HLX-034 | P2 | Billing page handles 'Stripe not configured' without retry storms | todo |  |
| HLX-035 | P1 | Verify Slack and email alert delivery into a local sink | todo |  |

## Day 11

| Step | P | Title | Status | Blocked on / owner decision |
|---|---|---|---|---|
| HLX-036 | P1 | Complete independent review of draft PR #21 (Auth0 foundation) | blocked | Merge blocked until Railway deploy behaviour is known |
| HLX-037 | P1 | Open a PR for security/login-open-redirect (dbb6822) | blocked | Local-only branch; needs owner go-ahead |
| HLX-038 | P2 | Auth0 frontend login PR after #21 | blocked | Depends on PR #21 |

## Day 12

| Step | P | Title | Status | Blocked on / owner decision |
|---|---|---|---|---|
| HLX-039 | P1 | Verify the AWS connector against a company-owned sandbox account | blocked | Needs read-only AWS sandbox credentials |
| HLX-040 | P2 | Verify the GCP connector against a sandbox billing export | blocked | Needs a GCP sandbox |
| HLX-041 | P2 | Verify the Azure connector against a sandbox subscription | blocked | Needs an Azure sandbox |

## Day 13

| Step | P | Title | Status | Blocked on / owner decision |
|---|---|---|---|---|
| HLX-042 | P1 | Run the GPU agent on one real GPU node | blocked | Needs a GPU host |
| HLX-043 | P2 | CLI smoke test against a local stack | todo |  |
| HLX-044 | P3 | CLI tests pass without disabling the asyncio plugin | todo |  |
| HLX-045 | P3 | Add SDK tests or remove the SDK from docs | todo |  |

## Day 14

| Step | P | Title | Status | Blocked on / owner decision |
|---|---|---|---|---|
| HLX-046 | P0 | Write the production deploy and rollback runbook for the platform the owner confirms | blocked | Depends on HLX-003 |
| HLX-047 | P1 | Backup and restore runbook with a drill on a disposable database | blocked | Needs production access for the real drill |
| HLX-048 | P1 | Monitoring: API, worker and Beat liveness alerts | blocked | Needs Sentry/hosting access |

## Day 15

| Step | P | Title | Status | Blocked on / owner decision |
|---|---|---|---|---|
| HLX-049 | P1 | Golden-path Playwright test: signup -> key -> ingest -> dashboard -> forecast | in_review | #53 |
| HLX-050 | P2 | Fix the frontend lint script (next lint was removed in Next 16) | todo |  |
| HLX-051 | P3 | Burn down ESLint errors (82 reported) | todo |  |

## Day 16

| Step | P | Title | Status | Blocked on / owner decision |
|---|---|---|---|---|
| HLX-052 | P2 | Share-link revocation endpoint and UI | todo |  |
| HLX-053 | P1 | Team member list and remove endpoints | in_review | #51 |
| HLX-054 | P2 | Team names unique per owner, not globally (no cross-tenant name oracle) | todo |  |

## Day 17

| Step | P | Title | Status | Blocked on / owner decision |
|---|---|---|---|---|
| HLX-055 | P3 | Archive the 68 stale root status markdown files under docs/archive | todo |  |
| HLX-056 | P3 | Remove the committed virtualenv backend/.venv311 | blocked | Needs owner OK |
| HLX-057 | P3 | Reduce mypy errors and make Type Check blocking for touched files | todo |  |

## Day 18

| Step | P | Title | Status | Blocked on / owner decision |
|---|---|---|---|---|
| HLX-058 | P1 | Confirm worker and Beat run in production | blocked | Needs hosting access |
| HLX-059 | P2 | Decide the GPU attribution rule (whole day vs hours run, GPU count per job) | blocked | Needs owner decision |
| HLX-060 | P2 | Hide the 'Demo Mode' button from real accounts | todo |  |

## Day 19

| Step | P | Title | Status | Blocked on / owner decision |
|---|---|---|---|---|
| HLX-061 | P1 | Decide the pricing unit and enable Stripe metering in test mode | blocked | Needs owner decision |
| HLX-062 | P2 | Publish terms, privacy policy and DPA | blocked | Business task |
| HLX-063 | P0 | Re-run this audit on the new main and update the readiness levels | todo |  |

## Day 20

| Step | P | Title | Status | Blocked on / owner decision |
|---|---|---|---|---|
| HLX-064 | P0 | Launch go/no-go review against LAUNCH-CRITERIA.md | blocked | Needs owner |
| HLX-065 | P2 | Cost ledger Step 6G proposal (cutover plan only, no code) | blocked | Step 6G needs explicit approval |


## Added during execution

| Step | Priority | Title | Status | Notes |
|---|---|---|---|---|
| HLX-066 | P1 | Upgrade next to >=16.4.5 | in_review (PR #31) | Day 3 |
| HLX-067 | P2 | Clear dev-only npm advisories in ESLint tooling | todo | Day 6 |
| HLX-068 | P2 | Fix the frontend lint script (`next lint` was removed in Next 16) | todo | Day 6; pre-existing on main |
| HLX-069 | P2 | Fix pre-existing `terraform validate` and `fmt` failures | todo | Day 8; pre-existing on main |
| HLX-070 | P1 | Production guard for GOOGLE_REDIRECT_URI | in_review (PR #40, stacked on #36) | Day 3; from HLX-002 review |
| HLX-071 | P3 | Normalise a trailing slash in API_BASE_URL | todo | Day 10; from HLX-002 review |
| HLX-072 | P2 | Inactive users: 401 not 400 in get_current_active_user; invites check is_active | todo | Day 7; from HLX-021 review |
| HLX-073 | P2 | Timezone-aware datetimes against timestamptz columns (naive utcnow audit) | todo | Day 7; from HLX-016 review |
| HLX-074 | P2 | Billing routes: map Stripe errors to 502 instead of an unhandled 500 | todo | Found by the HLX-025 sweep |
