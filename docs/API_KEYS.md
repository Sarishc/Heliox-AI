# API keys: who owns them and how long they last

**Keys belong to the team, not to the person who made them.**

- When someone leaves the team or is disabled, their keys go on working, so no pipeline stops by surprise.
- That person may still know the key. Settings flags it for owners and admins, who rotate or revoke it.
- Keys made before December 2026 have no recorded creator and can't be flagged. Rotating one records who did it.
- Rotating stops the old key at once. The new key has the same access and is valid for as long as the old one was made
  for. A revoked key can't be rotated.
- A key can have an expiry date. The team is reminded once, a week before, by Slack or email if alerts are set up
  (job `remind_of_expiring_api_keys`, daily at 09:30). Settings shows the warning either way.
- Deleting the team stops all its keys at once ([DATA_RETENTION.md](DATA_RETENTION.md)).
