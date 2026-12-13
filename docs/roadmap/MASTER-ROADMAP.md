# Heliox AI — master roadmap

Baseline: `main` at `177ea6a` (2026-12-07). Derived from `docs/product-audit/` (findings by
matrix ID F-NN). Step details live in `STEP-REGISTRY.json` (65 steps: 11 P0, 27 P1, 21 P2, 6 P3;
23 currently blocked on access or an owner decision). The day-by-day view is
`20-DAY-EXECUTION-PLAN.md`; ordering constraints are in `DEPENDENCY-MAP.md`.

## Where the product is

L1 developer-ready passes. L2 (internal demo) fails: onboarding is a dead end, invented
numbers appear, and opening `/forecast` logs the user out. Google SSO on `main` allows account
takeover. Fixes for most L2 failures already exist on the **local** branch `fix/full-product-pass`,
and the SSO fix is on the **local** branch `security/google-sso-hardening`. None is on `main`.

## Strategy

1. **Land existing work in small, reviewable PRs instead of rewriting it.** Port each fix from
   `fix/full-product-pass` as its own `feature/HLX-NNN-*` branch with its tests (registry
   `source` = `port:...`). A 69-file PR is not reviewable under the one-approval ruleset.
2. **Security P0s first:** SSO takeover (HLX-004), production URL guards (HLX-001/002), session
   model (HLX-019).
3. **Make CI catch what QA found:** API tests on PostgreSQL (HLX-016), a non-UTC leg (HLX-011),
   the wrong-tenant sweep (HLX-025), a golden-path e2e (HLX-049).
4. **Prove external dependencies with company-owned sandboxes:** cloud connectors, a GPU node,
   Stripe test mode. These are blocked on access, not on code.
5. **Release safety stays with the owner.** Automation never deploys, merges, publishes or
   changes Railway. HLX-003/046 produce the facts and runbooks the owner needs.

## Phases

| Phase | Days | Goal (readiness level) | Steps |
|---|---|---|---|
| A | 1–5 | stop the bleeding: security P0s, crash fixes, honest data → **L2** | HLX-001…018 |
| B | 6–10 | identity correctness; alert and billing verification → **L3** code-complete | HLX-019…035 |
| C | 11–14 | auth PRs, external sandboxes, release runbooks → **L3** verified | HLX-036…048 |
| D | 15–18 | quality gates, team management, hygiene → **L4** candidate | HLX-049…060 |
| E | 19–20 | pricing, legal, re-audit, go/no-go → **L5/L6** decision | HLX-061…065 |

## Market readiness (customer value)

The steps here make the product safe and correct. What a customer needs to adopt it and see measurable value (time to first insight, trusted numbers, realized savings, alerts, teams, docs, reliability) is in [MARKET-READINESS-ROADMAP.md](MARKET-READINESS-ROADMAP.md), items HLX-075 to HLX-117.

## Owner decisions needed (blocking)

| Decision | Step |
|---|---|
| Where production runs; does Railway auto-deploy from `main`? | HLX-003 |
| OK to push and open PRs for local branches (`security/google-sso-hardening`, `security/login-open-redirect`, slices of `fix/full-product-pass`) | HLX-004, HLX-037, every `port:` step |
| Session model (sliding refresh vs longer session) | HLX-019 |
| API keys on member removal | HLX-023 |
| May unverified users log in? | HLX-032 |
| GPU attribution rule | HLX-059 |
| Pricing unit | HLX-061 |
| Removing the committed virtualenv | HLX-056 |
| Cost ledger Step 6G | HLX-065 (explicit approval required) |

## Access needed (blocking)

Company-owned read-only AWS/GCP/Azure sandboxes; one GPU host; a Stripe test-mode account and
CLI; a Resend domain; Railway and Sentry read access for the owner-run checks.
