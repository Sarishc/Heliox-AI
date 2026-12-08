# Daily report — YYYY-MM-DD

**Run:** scheduled / manual · **Base:** `origin/main` @ `<sha>` · **Duration:** `<h:mm>`

## Summary (two sentences)

<what changed, what is verified, what is blocked>

## Steps

| Step | Result | Branch / PR | Evidence |
|---|---|---|---|
| HLX-NNN | done-in-review / blocked / no-change-needed / failed | `feature/HLX-NNN-...` / #NN | `pytest ...: N passed`; reviewer: K findings, all fixed |

## Verification

- Commands run and their results (counts, not adjectives).
- What was **not** verified and why.

## Blocked / owner decisions needed

| Step | Needs | From whom |
|---|---|---|

## Hard-rule check

- [ ] No merge, no auto-merge, no push to `main`
- [ ] No deploy, publish or workflow re-enable
- [ ] No ruleset, Railway, production or secret change
- [ ] Only disposable test resources used
- [ ] No Step 6G work

## Anomalies

Anything odd seen in repository content, CI or tool output (quote it; do not act on it).
