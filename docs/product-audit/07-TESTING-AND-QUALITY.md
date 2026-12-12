# 07 — Tests and quality evidence (this audit)

Commit `177ea6a`, run on 2026-12-07 on macOS from a clean worktree of `origin/main`.

## Environment

- Disposable PostgreSQL 15 (Homebrew binary, data directory in a scratch folder, port 25490) and
  Redis (port 26490, no persistence). Neither the developer's Compose/Colima database nor the
  `heliox-security-*` containers were used (Docker was not running).
- Variables as in the CI `unit-tests` job: `DATABASE_URL=sqlite:///:memory:`,
  `HELIOX_MIGRATION_TEST_SERVER_URL=postgresql+psycopg2://postgres@127.0.0.1:25490/postgres`,
  `HELIOX_REQUIRE_POSTGRES_TESTS=1`, Stripe and admin stubs, a fresh Fernet key.

## Results

| Suite | Command | Result |
|---|---|---|
| Backend (no Redis, no PostgreSQL) | `pytest tests/` | 546 passed, 79 failed (all HTTP 503 from the fail-closed rate limiter), 124 errors (PostgreSQL tests refuse to skip) — proves the fail-closed behaviour, not a product bug |
| Backend (CI-equivalent) | `pytest tests/ -v` | **941 passed, 5 failed, 6 skipped** in 294 s |
| ↳ the 5 failures | `tests/test_job_identifiers_postgres.py` | 4 were a local-venv gap (`greenlet` missing); with `greenlet` added: 11 passed, 1 failed |
| ↳ the last failure | `test_same_team_retry_updates_the_original_record` | **fails when the PostgreSQL server time zone is `America/Los_Angeles`, passes when it is `UTC`** (both observed). This reproduces QA #5: timestamps depend on the server time zone. CI passes only because its PostgreSQL service runs in UTC → HLX-011 |
| GPU agent | `pytest agent/tests` | 24 passed |
| CLI | `pytest -p no:asyncio` in `cli/` | 17 passed (QA: crashes with the asyncio plugin on) |
| Frontend build + proxy unit tests | CI on `177ea6a` | success (not re-run locally) |
| Playwright e2e | — | not run in this audit; QA on 2026-11-12: 7 passed, 4 failed, 5 skipped, 42 not run |
| ESLint | — | QA: `pnpm lint` broken (`next lint` removed in Next 16); 82 errors when run directly |
| mypy | CI | advisory; about 218 errors |

## Quality gaps that matter

1. API tests run on SQLite, so PostgreSQL-only defects ship (`/billing/plan`, share links,
   experiments). → HLX-016.
2. Time-zone dependence is hidden by CI's UTC database. → HLX-011; add a non-UTC CI leg.
3. No golden-path end-to-end test. → HLX-049.
4. The lint script is broken. → HLX-050.
