# 04 — Cost data pipeline, attribution, forecasting

Commit `177ea6a`.

## Flow

```
agent (NVML) ──► POST /ingest/usage ──► usage (busy, allocated GPU-hours)
customer/API ─► POST /ingest/cost  ──► cost_snapshots (date, provider, service, gpu_type, cost)
CSV (admin) ──► POST /admin/import/cost/csv ─┘
AWS CE / GCP BQ / Azure CM ─► Celery run_scheduled_syncs (every 5 min) ─► cost_snapshots
                         └─► (shadow) cost_source ledger (038), only with LEDGER_SHADOW_WORKER_ENABLED
cost_snapshots + usage + jobs ─► gpu_cost_attribution / analytics / recommendations / budgets / forecasts
```

## What is correct

- Ingestion is idempotent: re-posting 30 records gave 0 inserted and 30 updated (QA).
- Idle waste is cost × (1 − busy ÷ allocated), using the allocated capacity the agent reports
  (PR #10). Hand-checked in QA: $33,000 total and $19,250 idle.
- Job IDs are tenant-scoped (PR #14).

## What is wrong or unproven on `main`

| Issue | Matrix | Note |
|---|---|---|
| Timestamps shifted by the server's time zone (a `22:00Z` job came back as `15:00`) | — | QA #5; breaks midnight splitting on non-UTC hosts; fixed only locally (`5a426bf`) |
| Integration data is stored by **service** (`ec2`, `compute-engine`), not GPU type, and includes non-GPU services | F-17 | integration-fed teams get totals but no idle waste or per-model figures. The cost-ledger work (6D–6F, shadow) is the intended replacement; Step 6G (cutover) needs explicit approval |
| Azure parser read the currency as the cost | F-17 | QA #26; fixed only locally (`ae9a27c`) |
| Azure re-sync may double count the boundary day | F-17 | QA #32; ledger work addresses it |
| Attribution gives a job the whole day's spend for its GPU type and assumes one GPU per job | F-20 | owner decision |
| `/costs/top-teams` always empty | F-21 | QA #36 |
| Forecast says `lightgbm` while falling back to a simpler model | F-24 | QA #34 |
| Anomaly detector missed a planted 4× day | F-27 | fixed only locally |

## Shadow cost ledger (6D–6F)

Merged: schema (#16), service (#17, #18), cloud adapters and durable orchestration (#19). It is
shadow-only and off by default. The worker registers only with `LEDGER_SHADOW_WORKER_ENABLED`, is
never in Beat, and must not run in production. In this audit its PostgreSQL tests ran against a
disposable server (see `07`). Step 6G is **not** started and needs explicit approval.
