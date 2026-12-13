# Market-readiness roadmap: from "it runs" to "customers get measurable value"

**Written:** 2026-12-13, against `main` @ `412e950` and the open automation PRs.
**Builds on:** `MASTER-ROADMAP.md`, `LAUNCH-CRITERIA.md`, `STEP-REGISTRY.json` (HLX-001 to HLX-074) and the product audit in `docs/product-audit/`. Existing HLX items are referenced, not repeated. New items continue the numbering at **HLX-075**, and the registry has a matching entry for each.

The existing roadmap is mostly about the product being **safe and correct**: security, tenancy, broken pages and deploys. This roadmap adds what a real customer, an ML-infra or FinOps lead with GPU spend, needs to **adopt Heliox, trust it and see dollars saved**. Every item states:
- **Impact:** what the customer gains.
- **Pri:**
  - **P0** blocks a design partner from getting value.
  - **P1** is needed for self-serve public beta.
  - **P2** is needed for commercial scale.
- **Effort:**
  - **S** is a day or less.
  - **M** is 2–4 days.
  - **L** is a week or more.
- **Depends:** earlier items it needs.
- **Done when:** acceptance criteria, each checked by a test or recorded evidence.
- **Owner?** "yes" when the item needs the owner: accounts, credentials, pricing, legal or a product decision. Automation does the code around it but cannot finish it alone.

## What a customer needs to see value: the value chain

```
sign up → send first data (< 15 min) → trust the numbers → see savings with $ → act → see realized savings
            ↑ connectors, agent, CSV       ↑ reconciliation      ↑ evidence     ↑ alerts    ↑ savings ledger
```

Today on `main`, a user stalls at the first arrow. The onboarding fix (#28) and the golden path (#53) open it. After that, the largest gaps are:
- **Trust:** nothing reconciles Heliox totals with the provider's bill.
- **Proof of impact:** an applied recommendation is never followed up. A code search for realized-savings tracking finds nothing on `main`.

## A. First run and time to first insight

| ID | Item | Impact | Pri | Effort | Depends | Done when | Owner? |
|---|---|---|---|---|---|---|---|
| HLX-075 | **"Data received" in onboarding:** `/onboarding/status` reports `first_data_at`/`last_data_at` per source; the wizard shows a ready-to-run curl with the new key and turns green when data lands | The user knows within seconds that setup worked, instead of guessing | P0 | M | HLX-010 (#28) | API test: status shows no data, then ingest, then `first_data_at` is set; e2e: the wizard tick appears within 10 s of the ingest | no |
| HLX-076 | **Sample data for empty accounts:** load a clearly labelled sample dataset into the user's own team, and delete it in one click. Replaces the ambiguous Demo Mode toggle (HLX-060, #30) | Prospects see the product's value before wiring real data | P0 | M | HLX-060 | Rows are tagged `is_sample`; every page shows a "Sample data" badge; delete removes only sample rows; real data never mixes in (test) | yes: what the sample should show (#30 decision) |
| HLX-077 | **Empty states on every page:** say what data is missing and the next step (e.g. "forecast needs 7 days, you have 3") | No dead ends or invented numbers for new accounts (F-22, F-25, F-26) | P1 | M | HLX-075 | A new account visits every nav page: no 4xx/5xx and no placeholder numbers, and each page names its next step (Playwright) | no |
| HLX-078 | **Activation timestamps:** record signup, first key, first data, first dashboard view and first alert configured per team; admin-only funnel view | The owner can measure time to first insight and see where users drop off | P1 | S | HLX-075 | Timestamps set once each (test); admin endpoint returns median time per step | no |

## B. Connecting real data reliably

Existing items: HLX-039/040/041 (verify AWS, GCP and Azure against sandboxes, owner accounts), HLX-042 (agent on a real GPU node), HLX-043 (CLI smoke test), HLX-029 (Azure columns by name, #49), HLX-030 (sync state).

| ID | Item | Impact | Pri | Effort | Depends | Done when | Owner? |
|---|---|---|---|---|---|---|---|
| HLX-079 | **Integration health panel:** for each connector, last successful sync, rows imported, last error in plain language, "Sync now", and an alert when a source is stale for more than 36 h | Customers notice broken pipelines before trusting stale numbers | P0 | M | HLX-030 | A failing mocked connector shows its error text and stale badge; the stale alert fires once (test) | no |
| HLX-080 | **"Test connection" with exact missing permission:** the AWS, GCP and Azure validators name the missing IAM action, dataset role or Azure scope; setup guides with least-privilege policies | Setup succeeds the first time, and security teams approve read-only access | P1 | M | — | Mocked SDK permission errors map to named permissions (test); the guides' policies match what the code calls | yes: sandbox accounts to verify |
| HLX-081 | **CSV upload for team admins in the UI:** template download, row-level validation report, idempotent re-upload (F-16 is admin-key only today) | Customers without API access or with on-prem clusters still get data in | P1 | M | — | Upload with 2 bad rows: 98 imported and 2 rejected with reasons; re-upload imports 0 new rows (test + e2e) | no |
| HLX-082 | **Agent install one-liner and "agent seen" heartbeat:** Helm and Docker snippets with the key filled in; the UI shows each node's last report | Customers with their own GPUs see utilisation without a support call | P1 | M | HLX-042 | Heartbeat endpoint and UI badge tested with the agent's test client; install doc verified on one real node | yes: GPU node |
| HLX-083 | **Ingestion error log per team:** rejected records with reason, key used and time, visible to admins | Customers can fix their own pipeline without a support ticket | P1 | S | — | A bad ingest appears in the log with its reason; another team cannot see it (test) | no |

## C. Numbers customers can trust

Existing items: HLX-059 (attribution rule, owner decision), HLX-028 (`/costs/top-teams` empty), HLX-027 (forecast reports the model that actually ran), HLX-073 (timezone-aware writes), HLX-016 (API tests on PostgreSQL, **merged** as `412e950`).

| ID | Item | Impact | Pri | Effort | Depends | Done when | Owner? |
|---|---|---|---|---|---|---|---|
| HLX-084 | **Bill reconciliation:** per provider per month, Heliox's total against the invoice total (entered or imported), the difference, and a flag when it is over 1% | The single most important trust signal for a finance buyer | P0 | M | — | Seeded data with a known gap shows the exact difference and flag; no flag inside tolerance (test) | no |
| HLX-085 | **Golden dataset test:** a fixed fixture with hand-computed totals, idle waste, attribution and forecast bounds; CI checks every dashboard KPI against it | Number regressions are caught before customers see them | P1 | M | HLX-049 | One test asserts each `/costs/kpis`, idle-waste, attribution and forecast value against hand-computed figures | no |
| HLX-086 | **"As of" freshness and late-data restatement:** every number shows its data date; re-ingesting a restated day (cloud bills change for about 72 h) replaces it instead of duplicating it | No silent double counting, and customers know how current a number is | P1 | S | — | Re-ingesting a changed day updates the total once (test); the UI shows "as of" | no |
| HLX-087 | **Currency correctness:** non-USD costs are stored with their currency and either converted at a dated rate or refused with a clear error, never summed as USD | Multinational customers get correct totals | P1 | M | HLX-029 | An EUR row is never added raw to USD totals (test) | yes: FX rate source |

## D. Savings with the dollar impact shown, and proof of impact

Existing: F-30 (idle-GPU recommendation correct; apply/dismiss untested); F-20 (idle-waste maths correct).

| ID | Item | Impact | Pri | Effort | Depends | Done when | Owner? |
|---|---|---|---|---|---|---|---|
| HLX-088 | **Recommendation evidence:** each recommendation shows the data behind it (utilisation, idle hours, data window), its confidence, $/month and the exact step to act; the maths is hand-checked in tests | Customers act on recommendations because they can verify them | P0 | M | — | API returns evidence fields; hand-computed $ matches for each recommendation type (test) | no |
| HLX-089 | **Realized-savings ledger:** applying a recommendation stores the affected resource's baseline daily cost; after 7 and 30 days Heliox computes realized against estimated savings; the dashboard shows "Saved so far: $X" | **Proves Heliox's ROI** in the customer's own numbers: the renewal argument | P0 | L | HLX-088 | Apply, then a lower cost afterwards, gives a realized saving equal to baseline minus actual × days (test); no saving when cost did not drop; per-team isolation (test) | no |
| HLX-090 | **Monthly value report:** email and PDF for the buyer: spend, change, saved, and the top 3 open opportunities in $ | Keeps the economic buyer engaged without logging in | P1 | M | HLX-089, HLX-031 | Report numbers match the API for a seeded month; delivered to the outbox (test) | no |
| HLX-091 | **More recommendation types:** spot or preemptible eligibility, right-sizing (GPU type against measured utilisation), commitment coverage | More of the bill becomes addressable | P2 | L | HLX-088 | Each type is tested on a fixture with hand-computed savings | no |

## E. Alerts and reports

Existing: HLX-035 (one over-budget event gives exactly one Slack and one email, this run), HLX-026 (#48 scoped budgets), HLX-031 (#50 dev outbox), F-27 (anomaly fix on a local branch), HLX-052 (share-link revoke).

| ID | Item | Impact | Pri | Effort | Depends | Done when | Owner? |
|---|---|---|---|---|---|---|---|
| HLX-092 | **"Send test alert" and per-type routing:** choose Slack and/or email per alert type; a quiet-hours digest instead of repeats | Alerts people trust and do not mute | P1 | M | HLX-035 | The test button delivers to the sinks; routing respected; repeats are collapsed (test) | no |
| HLX-093 | **Anomaly alerts that explain themselves:** which provider, GPU type or job drove the spike, against which baseline | An alert becomes an action, not an investigation | P1 | M | F-27 fix | A planted spike is detected and the driver is named (test) | no |
| HLX-094 | **Scheduled report delivery by email:** the weekly report exists for Slack only (`send_weekly_report_task`); add email and a per-team schedule | Stakeholders who live in email are covered | P2 | M | HLX-031 | Weekly email appears in the outbox on schedule (test) | no |

## F. Team and roles

Existing: HLX-053 (#51 member list/remove, owner-role escalation fixed), HLX-022 (#42 active team), HLX-023 (key lifecycle, owner decision), HLX-072.

| ID | Item | Impact | Pri | Effort | Depends | Done when | Owner? |
|---|---|---|---|---|---|---|---|
| HLX-095 | **Members and invites UI:** list, invite, change role, remove; only owners touch the owner role | Teams onboard colleagues without support | P1 | M | HLX-053 | e2e: an owner invites, the invitee joins, the owner changes their role and then removes them | no |
| HLX-096 | **Team switcher UI** for multi-team users | Consultants and agencies can manage several clients | P1 | S | HLX-022 | e2e: switching changes every page's data | no |
| HLX-097 | **Add-member only through invite or consent:** today an admin can add any existing user by id (HLX-053 review) | Nobody is pulled into a tenant without agreeing | P1 | S | HLX-053 | Direct add of a non-invited user is refused (test) | no |
| HLX-098 | **Audit log page for admins**, built on existing audit events | Security reviews pass; admins see who changed what | P2 | S | — | Viewer refused; events listed for the team only (test) | no |

## G. Pricing, plans and billing readiness

Existing: HLX-061 (pricing unit, owner), HLX-033 (Stripe test-mode re-run), HLX-034, HLX-074 (Stripe errors → 502), HLX-009. **No live billing changes by automation.**

| ID | Item | Impact | Pri | Effort | Depends | Done when | Owner? |
|---|---|---|---|---|---|---|---|
| HLX-099 | **Plan and usage page:** what the plan includes, current use, what happens at a limit; each limit enforced the same way in the API | No surprise lockouts; upgrade prompts at the right moment | P1 | M | HLX-061 | One test per limit for enforcement; the page shows use against the limit | yes: limits and prices |
| HLX-100 | **Trial without a card:** a time-limited trial of the paid plan, an expiry email, and a downgrade that keeps data | Lower adoption friction | P1 | M | HLX-061 | Trial start, expiry and downgrade tested with a frozen clock; data kept | yes: trial terms |

## H. Docs and in-app help

| ID | Item | Impact | Pri | Effort | Depends | Done when | Owner? |
|---|---|---|---|---|---|---|---|
| HLX-101 | **One accurate quickstart:** signup → key → send data (curl, agent, CSV) → dashboard; the commands are the golden-path test's own; the ~68 stale root status docs move to `docs/archive/` (see README PR #22) | New users and evaluators succeed without a call | P0 | M | HLX-049 | Every command in the quickstart runs in CI (doc test); the root has only current docs | no |
| HLX-102 | **API reference from OpenAPI** with auth examples; SDK and CLI documented or removed (F-38, F-39) | Engineers integrate in an afternoon | P1 | M | — | Published reference builds in CI; every example request passes against the test app | no |
| HLX-103 | **"How is this calculated?" help:** a tooltip on every metric (idle waste, utilisation, attribution, forecast method) | Trust through transparency | P1 | S | HLX-059 | Every KPI has a definition (UI test lists none missing) | no |

## I. Reliability and observability

Existing: HLX-046/047/048/058 (deploy, backup, monitoring, worker in production; owner platform).

| ID | Item | Impact | Pri | Effort | Depends | Done when | Owner? |
|---|---|---|---|---|---|---|---|
| HLX-104 | **Single-run scheduler jobs:** a per-policy or per-job lock so overlapping Celery ticks cannot double-alert or double-import (found in the HLX-035 review) | No duplicate alerts or rows during a slow tick | P1 | S | — | Two concurrent ticks on PostgreSQL produce one alert (test) | no |
| HLX-105 | **Service level objectives and error tracking:** request latency and error-rate metrics with alert thresholds; release-tagged errors; a synthetic golden-path check against staging | Outages are found by Heliox, not customers | P1 | M | HLX-046, HLX-049 | Metrics exposed and alert rules in the repo; synthetic check documented | yes: monitoring accounts, staging |
| HLX-106 | **Celery robustness:** retries with backoff, dead-letter logging and idempotent tasks for syncs and reports | A failed sync is retried, not lost | P1 | M | — | A forced transient failure is retried and succeeds once (test) | no |

## J. Security and compliance basics

Existing: HLX-019/020 (session model, owner), HLX-032 (unverified login, owner), HLX-005/007/011/021–025 (in review), HLX-062 (terms, privacy, DPA: owner and legal), HLX-036/037 (Auth0, open redirect).

| ID | Item | Impact | Pri | Effort | Depends | Done when | Owner? |
|---|---|---|---|---|---|---|---|
| HLX-107 | **Webhook URL validation (SSRF):** Slack webhook URLs are stored and POSTed to with no host check, so a team admin can target internal addresses. Require https and a public address (hooks.slack.com in production), checked on save and at send time; localhost allowed only in dev | Removes a server-side request forgery path | **P0** | S | — | Internal, metadata and http URLs refused on save and at send; hooks.slack.com accepted; a localhost sink works only when ENV=dev (tests) | no |
| HLX-108 | **Data export and team deletion:** an owner can export all team data and delete the team; a documented retention period | GDPR and procurement basics; customers can leave cleanly | P1 | M | — | Export contains every table's rows for the team; deletion leaves zero rows for the team (test on PostgreSQL) | yes: retention period |
| HLX-109 | **API key hygiene:** last-used time, expiry reminders, rotate from the UI; keys created by a removed member are flagged | Reduces leaked or orphaned key risk | P1 | S | HLX-023 | last_used updates on use; a removed member's keys are flagged (test) | yes: HLX-023 decision |
| HLX-110 | **Security and trust pack:** encryption at rest and in transit, tenancy model, sub-processors, incident contact | Unblocks security questionnaires | P1 | S | HLX-062 | Document reviewed by the owner | yes |

## K. Performance

| ID | Item | Impact | Pri | Effort | Depends | Done when | Owner? |
|---|---|---|---|---|---|---|---|
| HLX-111 | **Load test the read paths at target scale:** for example one year × 50 GPU types × 20 teams, with about 10 M usage rows; p95 under 500 ms for the dashboard endpoints; add indexes or rollups where they miss | Large customers get a fast dashboard | P1 | M | — | Load-test report in the repo with p95 per endpoint at that scale | no |
| HLX-112 | **Daily rollup tables** for large tenants, if HLX-111 shows the need | Scales past the target | P2 | L | HLX-111 | Rollup totals equal the raw totals (test) | no |

## L. UX polish

Existing: HLX-060 (hide Demo Mode for real accounts), F-22 Analytics mock data and F-23 "Demo Team" label (fixes in #30), HLX-068/050 (frontend lint script).

| ID | Item | Impact | Pri | Effort | Depends | Done when | Owner? |
|---|---|---|---|---|---|---|---|
| HLX-113 | **Consistent loading, error and empty states; no retry storms; dates in the user's timezone; currency formatting** | The product feels finished | P1 | M | HLX-077 | Playwright visits every page with a failing API and sees one error state and no request loop | no |
| HLX-114 | **Accessibility pass:** form labels tied to inputs (the onboarding labels have no `htmlFor`, found in HLX-049), keyboard navigation, contrast | Usable by everyone; needed by enterprise buyers | P1 | S | — | axe-core in Playwright reports no serious violations on the main pages | no |

## M. Support and feedback loops

| ID | Item | Impact | Pri | Effort | Depends | Done when | Owner? |
|---|---|---|---|---|---|---|---|
| HLX-115 | **"Report a problem" in the app:** sends the page, the request id and an optional message to the inbox the owner chooses | Problems reach the team with context | P1 | S | HLX-031 | The message lands in the outbox with the request id (test) | yes: support inbox |
| HLX-116 | **Activation funnel analytics:** privacy-respecting, built on HLX-078's timestamps; no third-party tracker unless the owner picks one | The team learns where users get stuck | P1 | S | HLX-078 | Funnel counts match the seeded events (test) | yes: tool choice |
| HLX-117 | **Changelog and "What's new"** for design partners | Partners see progress and stay engaged | P2 | S | — | Page renders from a changelog file | no |

## Recommended order

Within the rules (no merges, deploys, credentials or billing changes), these can be done in code now, in this order:

1. **HLX-107** webhook SSRF (P0 security, S)
2. **HLX-075** "data received" in onboarding (P0, M)
3. **HLX-088** recommendation evidence and hand-checked maths (P0, M)
4. **HLX-089** realized-savings ledger (P0, L): the ROI proof
5. **HLX-084** bill reconciliation (P0, M): the trust signal
6. **HLX-079** integration health (P0, M)
7. **HLX-101** accurate quickstart and doc archive (P0, M)
8. **HLX-077** empty states, then **HLX-083** ingestion error log, then **HLX-095** members UI
9. **HLX-104** single-run scheduler jobs, then **HLX-085** golden dataset test, then **HLX-097** invite-only member add

These need the owner first: HLX-076 (what sample data shows), 080 (sandbox accounts), 082 (GPU node), 087 (FX source), 099 and 100 (pricing and trial terms), 105 (monitoring accounts), 108 (retention period), 109 (HLX-023 decision), 110 and 115 (legal, support inbox), 116 (analytics tool). These are in addition to the earlier open decisions: HLX-003, 019, 023, 032, 037, 056, 059, 061 and 065.

## How this changes the launch criteria

Proposed additions to `LAUNCH-CRITERIA.md`, for the owner to accept:
- **Private beta:**
  - first data visible within 15 minutes of signup, with the "data received" tick (HLX-075)
  - bill reconciliation within 1% for each connected provider (HLX-084)
- **Public beta:**
  - realized savings shown for applied recommendations (HLX-089)
  - quickstart commands tested in CI (HLX-101)
  - webhook SSRF closed (HLX-107)
- **Commercial launch:**
  - monthly value report delivered (HLX-090)
  - data export and deletion (HLX-108)
  - trust pack (HLX-110)
