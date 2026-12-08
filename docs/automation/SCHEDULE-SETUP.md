# Daily schedule setup

Target: every day at **09:00 America/Los_Angeles**, a Claude Code cloud scheduled task runs
`DAILY-EXECUTION-PROMPT.md` against `Sarishc/Heliox-AI`.

## Status (2026-12-07)

**BLOCKED, awaiting the owner's explicit authorization.**

Verified so far:

- The account can reach the cloud scheduled-task API: `RemoteTrigger list` returned HTTP 200 with
  an empty list (no scheduled tasks exist yet).
- Nothing was created. Creating a recurring agent that opens PRs every day is an outward-facing
  standing action, so it needs the owner's own "yes".

## How to create it (after authorization)

In Claude Code: `/schedule` → create a recurring task:

- Repository: `Sarishc/Heliox-AI`
- Schedule: cron `0 9 * * *`, time zone `America/Los_Angeles`. If only UTC is accepted: `0 17 * * *`
  during PST and `0 16 * * *` during PDT; check `next_run_at` after creating it.
- Prompt: the block in `DAILY-EXECUTION-PROMPT.md`.
- Connectors: none needed; GitHub access comes from the repository connection.

Then verify: `get` shows `enabled: true` and a `next_run_at` of the next 09:00 Pacific; after the
first run, `list_runs` shows a session and its report.

## Limits of a cloud run (be honest about them)

- It sees only what is pushed to GitHub. Local-only branches (`security/google-sso-hardening`,
  `fix/full-product-pass`, …) are invisible to it, so `port:` steps must re-derive changes.
- It cannot reach the developer's machine, Docker containers, Railway or production. It must start
  its own disposable PostgreSQL and Redis inside its sandbox, or rely on CI for PostgreSQL tests.
- It never merges; PRs pile up until a human reviews them. Keep at most ~5 open automation PRs:
  the prompt tells the agent to fix open PRs before starting new steps.
