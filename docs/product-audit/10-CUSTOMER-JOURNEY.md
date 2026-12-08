# 10 — Customer journey on `main` today

Commit `177ea6a`. Each step names what a new ML-infra lead would experience and the matrix ID
behind it. "Today" = `main`, not the unmerged local branches.

| # | Step | Today | Matrix | What "good" looks like |
|---|---|---|---|---|
| 1 | Lands on the marketing page / README | README is being refreshed in PR #22; 68 stale status files at the root claim things the code contradicts | — | one accurate README; history archived |
| 2 | Signs up with email or Google | password signup works; Google SSO has an account-takeover risk; Auth0 not on main | F-01, F-05, F-07 | one safe sign-in method, verified email |
| 3 | Verifies email | works only with Resend configured; unverified users can log in anyway | F-04 | — |
| 4 | Onboarding: create key, send data | **dead end**: the key lands in a second team the dashboard does not read | F-14 | key belongs to the user's team; the wizard shows a curl and a "data received" tick |
| 5 | Connects AWS/GCP/Azure | needs live credentials; never proven against a real account; syncs need a worker | F-17 | sandbox-verified connectors; sync status visible |
| 6 | Installs the GPU agent (Helm) | chart exists; agent never run on a real GPU | F-19 | one documented install verified on a real node |
| 7 | Sees the dashboard | totals correct; the Analytics page shows invented numbers; top bar says "Demo Team" | F-21, F-22, F-23 | only the team's own data, clear empty states |
| 8 | Opens Forecast | **logged out** (401 → redirect to login) | F-25 | forecast or a clear "need N days of data" |
| 9 | Sets a budget and alerts | budget update → 500; Slack and email delivery never verified | F-28, F-29 | breach produces one alert |
| 10 | Shares a report | every valid share link → 500 | F-31 | link works, expires, can be revoked |
| 11 | Invites a teammate | works through the API; UI not verified | F-12 | — |
| 12 | Stays logged in for a working day | logged out after 30 minutes | F-02 | — |
| 13 | Upgrades to a paid plan | plan endpoint 500 on PostgreSQL; checkout last verified in July on another branch | F-32 | test-mode checkout → plan active, verified on `main` |

**Net:** a new user cannot get from signup to trusted insight on `main` today. Most of the
blockers at steps 4, 7, 8, 9, 10 and 13 already have fixes on the local `fix/full-product-pass`
branch. The fastest path to L2/L3 is to land that work in reviewable slices (see the roadmap),
not to rewrite it.
