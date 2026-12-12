# 05 — Cloud integrations, GPU agent, CLI, SDK

Commit `177ea6a`.

## Cloud integrations

| Provider | Data source | Permissions needed (read-only) | Real-account evidence | Mocked evidence |
|---|---|---|---|---|
| AWS | Cost Explorer `GetCostAndUsage` | `sts:GetCallerIdentity`, `ce:GetCostAndUsage` | none | `test_cloud_integrations_e2e.py`; QA: totals match a faked client to the cent |
| GCP | BigQuery billing export | BigQuery Data Viewer on the billing dataset | none | same |
| Azure | Cost Management query | Cost Management Reader | none | same; parser bug found (QA #26), fixed only locally |

Connect runs a real credential check, so the UI cannot connect without live credentials. "Sync
now" queues a Celery task; without a running worker nothing happens (QA #33).

**Status: UNVERIFIED against any real cloud account.** A launch claim of "connect your AWS/GCP/Azure
account" needs one sandbox per provider, owned by the company, with read-only roles.
None of the providers enumerates compute inventory; GPU attribution from integration data
cannot be marketed as verified inventory (`docs/DEEP_AUDIT.md` CLOUD-07).

## GPU agent (`agent/`)

- 24/24 unit tests pass (run in this audit).
- Exits if NVML is missing; fake data only with `--mock`. The key comes from an env var or
  file, never a flag. An ingest-only key is enough.
- Images build in CI; publishing is a separate, approval-gated `agent-release.yml`.
- **Never run on a real GPU host** in any recorded evidence → UNVERIFIED in the field.

## CLI (`cli/`)

- 17/17 tests pass only with `-p no:asyncio` (run in this audit; QA saw a crash otherwise).
- Never run against a live API.

## SDK (`sdk/heliox_sdk.py`)

- One 1.2 KB file, no tests, no packaging. Either test and publish it or drop it from the
  marketing surface.
