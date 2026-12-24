# Team data: export, deletion and retention

| What | Rule |
|---|---|
| Deleting a team | An owner does it under Settings. Access stops at once: sessions, API keys, share links, invites, cloud syncs and alerts. |
| Undoing it | An owner can restore the team for **30 days**, from onboarding or Settings. |
| After 30 days | The nightly job `erase_deleted_teams` (04:30, Celery Beat) removes every row and report file of the team. |
| Export | An owner can download a zip at any time, also during the 30 days. |

## Export

`GET /api/v1/teams/{id}/export` returns one JSON-lines file per table, plus `users.jsonl` (id, email and name of the
members) and `export.json` (rows per table). Columns that hold passwords, keys, tokens or their hashes are left out.

## What erasing covers

- Every table with the team's rows. The tables are read from the models, and
  `tests/test_team_deletion.py` fails if a new table has no path to a team. The job checks for leftovers before it
  commits; if any are found it keeps the rows, logs an error and tries again the next night.
- The team's folder under `REPORT_STORAGE_PATH`. The worker that runs the job must see the same storage as the API.

## What it does not cover

- **User accounts.** A person can belong to several teams, so accounts stay when a team is erased.
- **Database backups.** An erased team stays in backups until they expire. Keep that period in the privacy policy.
- **Stripe.** Customer and invoice records stay with Stripe. A team with a running subscription can't be deleted until
  the subscription is cancelled.
- **Logs.** Application logs can hold the team's id.
