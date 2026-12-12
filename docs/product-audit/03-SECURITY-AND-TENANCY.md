# 03 — Security, identity and tenancy

Commit `177ea6a`. Matrix IDs refer to `02-FEATURE-MATRIX.md`.

## Findings, ranked

| # | Finding | Sev | Evidence | Status of fix |
|---|---|---|---|---|
| SEC-1 | Google SSO can link an unverified provider email to an existing account and auto-join any team whose SSO is on without domain enforcement (F-05) | S1 | `oauth_google.py:389-421` (no `verified_email` check, adds VIEWER membership); `:211-217` (no enforcement → allow all) | fixed on local `security/google-sso-hardening` (`7a05427`, `bff717a`, `abbaa00`); **not on main, no PR** |
| SEC-2 | OAuth open redirect and error-text reflection | S1 | `auth_oauth.py:86` `request_data.redirect_uri` is used as the post-login target; `:224` puts `str(e)` into the redirect URL | same local branch |
| SEC-3 | OAuth state in a per-process dict | S2 | `oauth_google.py:28-30` (comment: "in production, use Redis") | same local branch (`bff717a`, Redis-backed) |
| SEC-4 | `FRONTEND_URL` defaults to `http://localhost:3000` and is not validated in production (F-41) | S1 | `core/config.py:180`; validator `:314-357` | **HLX-001** (this run) |
| SEC-5 | 30-minute JWT vs 7-day cookie; no refresh; a password reset does not revoke sessions (F-02, F-03) | S1/S2 | `auth/security.py:20`; two constants (`core/security.py:24` = 7 days) | owner decision on the session model |
| SEC-6 | Session team resolution ignores `is_active` and picks an arbitrary team for multi-team users (F-09, F-10) | S2 | `auth/team_resolution.py` (`.first()`, no `is_active`) | open |
| SEC-7 | Team API keys survive their creator's removal | S2 | keys belong to the team; nothing revokes them when a member leaves | open; owner decision (keys are team assets vs. personal) |
| SEC-8 | Assistant returns raw exception text on 500 | S3 | `api/routes/assistant.py` `detail=str(exc)` | open |
| SEC-9 | Platform-wide demo status readable without credentials when demo routes are mounted | S3 | QA #28; demo routes mount only in dev/`DEMO_MODE` | fixed on local `fix/full-product-pass` (`d78bdc4`) |
| SEC-10 | Callback codes appear in `next dev` logs | S3 | known gap reported by the Auth0 work; dev-only | open |
| SEC-11 | A committed virtualenv (`backend/.venv311`, 43 files) | S4 | `git ls-files backend/.venv311` | open; deletion needs owner OK |

## Controls verified as present

- HS256 only, `exp` and `sub` required (`auth/deps.py`); logout blacklists tokens in Redis.
- Rate limiting fails closed (503) without Redis. This audit observed it directly: without Redis,
  79 API tests failed with 503. Brute-force lockout (QA: 429).
- CSRF middleware, security headers, CORS that refuses localhost origins in production
  (`config.py:327-338`).
- Integration credentials are Fernet-encrypted; production and staging refuse to start without a
  key (`config.py:340-347`).
- Tenant-scoped job IDs (migration 037, PR #14); tenant-isolation tests pass (`07`).
- Repository: `Protect main` ruleset 26575671 is active with no bypass actors and rules
  `deletion`, `non_fast_forward`, `pull_request`, `required_status_checks` (read with `gh api`
  in this audit). Deploy and Helm publish are manual and gated by environments (PR #20).

## Residual repository risks (not code)

- The local admin `gh` token can edit repository rules: a human-process risk, not fixable in code.
- PR #19's merge is attributed to `Sarishc` with an unknown operator.
- mypy runs advisory-only (`continue-on-error: true` in `ci.yml`), with about 218 existing errors.
