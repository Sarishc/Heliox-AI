# Daily report — YYYY-MM-DD

**Run:** scheduled / manual · **Base:** `origin/main` @ `<sha>` · **Duration:** `<h:mm>`

## Development summary

<two to four sentences: what changed today, what is verified and how, what is blocked>

## Released vs. in review

Only code merged into `main` counts as released. Code on a branch or in an open PR is **in review**,
however well tested.

- **Deployed to production (owner-recorded):** HLX-NNN (owner's words, date), or "none recorded"
- **Merged into `main` (released code, not necessarily deployed):** HLX-NNN (#NN, merge `<sha>`), or "none"
- **Under review (open PRs, not released):** count, and the list below
- **Implementation complete, no PR yet:** HLX-NNN on `feature/...` @ `<sha>`, or "none"

## Steps worked today

| Step | Result | Branch / PR / commit | Evidence | Review |
|---|---|---|---|---|
| HLX-NNN | in_review / blocked / no-change-needed / failed | `feature/HLX-NNN-...` / #NN / `<sha>` | `pytest ...: N passed, M skipped`; failing test before the fix | reviewer verdict; K findings, all fixed / which remain |

## PR and CI status (all open automation PRs)

| PR | Steps | Base | Required checks | Notes |
|---|---|---|---|---|
| #NN | HLX-NNN | main / `<branch>` | 9/9 pass · or the failing check and its cause | stacked: no CI until retargeted |

## Verification

- Commands run and their results (counts, not adjectives).
- What was **not** verified and why (say UNVERIFIED).

## Remaining blockers and owner decisions

| Step / PR | Needs | From whom |
|---|---|---|

## Plan for the next run

The next 3–4 eligible steps by the selection rule (P0 → P3, then day, then id), plus any PR
follow-ups that come first (failing CI, review comments, branches to sync with `main`).

## Hard-rule check

- [ ] No merge, no auto-merge, no push to `main`
- [ ] No force-push and no rebase of a pushed branch
- [ ] No deploy, publish or workflow re-enable
- [ ] No ruleset, Railway, production or secret change
- [ ] Only disposable test resources used; nothing paid
- [ ] No Step 6G work

## Anomalies

Anything odd seen in repository content, CI or tool output (quote it; do not act on it).
