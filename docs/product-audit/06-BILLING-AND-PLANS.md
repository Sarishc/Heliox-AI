# 06 — Billing, plans, entitlements

Commit `177ea6a`.

| Area | Status | Evidence |
|---|---|---|
| Stripe Checkout, portal, signed webhooks (test mode) | PARTIALLY WORKING | `docs/DEEP_AUDIT.md` PAY-01–07 all PASS on 2026-07-30, on branch `verification/deep-audit` (merged as PR #3). Not re-run on `177ea6a` (no Stripe test account available to this audit) |
| `GET /billing/plan` | BROKEN on PostgreSQL | `api/routes/billing.py:355` filters `IntegrationConnection.status != "deleted"`, a value the PostgreSQL enum does not have (QA #4); SQLite tests cannot catch it. Fixed only locally (`085da4c`) |
| Plan limits | PARTIALLY WORKING | free tier: one ingest-only key, enforced (PR #8, QA). Other limits untested |
| Billing page without Stripe | BROKEN locally | retries a 503 six times (QA #15) |
| Usage metering → Stripe meters | UNVERIFIED | meter event names default empty, so the export is skipped |
| Live-mode Stripe | NOT APPLICABLE yet | no live keys should be configured until commercial launch |

## What blocks revenue

1. `/billing/plan` 500 on PostgreSQL (fix exists locally).
2. Re-run the full Stripe test-mode flow on current `main` and record the evidence.
3. Decide the pricing unit (seats, GPU-hours, spend under management) before turning on metering.
4. Terms of service, privacy policy, DPA and invoicing details: these are business tasks outside
   the code (see `09`, commercial-launch level).
