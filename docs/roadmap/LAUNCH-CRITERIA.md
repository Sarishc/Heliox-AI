# Launch criteria

Measured against `docs/product-audit/09-READINESS-LEVELS.md`. Every criterion needs recorded
evidence (command and output, test name, screenshot or the owner's written statement). "It should
work" is not evidence.

## Private beta (design partners, no payment) — gate for inviting the first external user

- [ ] L2 checks all PASS (onboarding → first data, no invented numbers, no 4xx/5xx on main pages
      for a session user, session survives one working hour).
- [ ] No known S1 security finding open on `main` (SEC-1, SEC-2, SEC-4, SEC-5).
- [ ] Tenant-isolation sweep and RBAC matrix run in CI and pass.
- [ ] At least one cloud connector verified against a real sandbox, **or** beta users are told to
      send data through the API/agent only.
- [ ] GPU agent verified on one real GPU node.
- [ ] The production platform, deploy process and rollback are documented and owner-approved.
- [ ] Backups exist and one restore has been drilled (owner-run).

## Public beta (self-serve signup)

- [ ] Private-beta criteria.
- [ ] Email verification and reset deliver in production.
- [ ] Golden-path e2e green in CI.
- [ ] Monitoring alerts on API, worker and Beat liveness.
- [ ] Terms and privacy policy published.

## Commercial launch (taking money)

- [ ] Public-beta criteria.
- [ ] Stripe test-mode flow re-verified on the release commit.
- [ ] Pricing unit decided; metering verified in test mode.
- [ ] Live Stripe keys configured by the owner (never by automation).
- [ ] DPA and security questionnaire answers ready.
- [ ] Owner-signed go/no-go record (HLX-064).
