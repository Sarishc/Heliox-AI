# Daily schedule setup

Target: every day at **09:00 America/Los_Angeles**, a Claude Code cloud scheduled task runs
`DAILY-EXECUTION-PROMPT.md` against `Sarishc/Heliox-AI`.

## Status (2026-12-08): ACTIVE

The owner authorised the recurring task on 2026-12-07. It was created after a read-only cloud
environment check passed.

| Field | Value |
|---|---|
| Scheduled task | `trig_01CUAqhx4kPx9b5QBrEW7FYx`, <https://claude.ai/code/routines/trig_01CUAqhx4kPx9b5QBrEW7FYx> |
| Schedule | cron `0 16,17 * * *` (UTC). The scheduler is UTC-only (its API silently drops `timezone` fields), so it fires at both 16:00 and 17:00 UTC; the prompt's first step checks the America/Los_Angeles hour and stops at once unless it is 09. Result: exactly one working run at 09:00 Pacific every day, PST or PDT, with no change needed in March or November. The skipped fire does no work. |
| First run | `2026-12-08T16:05Z` fire skips (08:05 PST); `2026-12-08T17:0xZ` fire works (09:0x PST). The scheduler adds a few minutes of jitter. |
| Repository | `https://github.com/Sarishc/Heliox-AI` |
| Environment | `env_016sxJAAaGGcMrmVrGZftGoA` (Anthropic cloud, "Default") |
| Model | `claude-sonnet-5-5` |
| Tools | Bash, Read, Write, Edit, Glob, Grep, Agent (Agent is needed for the independent reviewer) |
| Connectors | **none** (`clear_mcp_connections`). Without this, the account's connectors would be attached, including Vercel, Stripe, Supabase and Gmail, and the task needs none of them. |
| Prompt | the block in `DAILY-EXECUTION-PROMPT.md`. If you edit that file, update the task's prompt too (`/schedule` → update). |

### Environment check (2026-12-08, one-off task `trig_01KraG3TZTqiubZT2ut5PLy4`)

- PASS: clone and fetch; all state files readable on `origin/docs/product-audit-roadmap`.
- PASS: network to PyPI and npm.
- PASS: `git push --dry-run` of a new branch.
- PASS: PR listing through `gh api` REST.
- Needs setup each run: there is no PostgreSQL server (apt and root are available, so it is
  installed), Python is 3.13 (CI uses 3.11), and `redis-server` is present.
- FAIL, worked around: `gh pr` and `gh issue` (GraphQL is blocked). The prompt uses `gh api` REST.

To pause: open the task URL and disable it. Deleting is only possible on claude.ai.

## Limits of a cloud run (be honest about them)

- It sees only what is pushed to GitHub. Local-only branches (`security/google-sso-hardening`,
  `fix/full-product-pass`, …) are invisible to it, so `port:` steps must re-derive changes.
- It cannot reach the developer's machine, Docker containers, Railway or production. It must start
  its own disposable PostgreSQL and Redis inside its sandbox, or rely on CI for PostgreSQL tests.
- It never merges; PRs pile up until a human reviews them. With more than 8 open automation
  PRs the prompt limits a run to 3 new steps and review fixes come first.
