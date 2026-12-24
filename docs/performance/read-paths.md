# Speed of the read endpoints at scale

Written by `backend/scripts/load_test_reads.py` on 2026-12-16.

- Data: 365,000 cost snapshots, 9,855,000 usage snapshots, 100,000 jobs, in 20 teams.
- Load: 100 requests for each address, 4 at a time, to one API process.
- Machine: Darwin arm64, 8 cores, PostgreSQL 15.20 (Homebrew).
- Target: 95 of 100 requests answered within 500 ms.

| Page | Request | Median | 95 % within | Size | Target met |
|---|---|---:|---:|---:|---|
| Overview | `/costs/kpis` | 29 ms | 52 ms | 0 KB | yes |
| Overview | `/costs/top-models` | 74 ms | 177 ms | 1 KB | yes |
| Overview | `/costs/top-projects` | 20 ms | 35 ms | 0 KB | yes |
| Overview | `/recommendations/savings` | 21 ms | 23 ms | 0 KB | yes |
| Overview | `/forecast/spend?horizon_days=7&allow_empty=true` | 27 ms | 98 ms | 14 KB | yes |
| Alerts | `/anomalies?include_explain=true` | 128 ms | 241 ms | 26 KB | yes |
| Budgets | `/budgets/status` | 20 ms | 22 ms | 0 KB | yes |
| Reconciliation | `/reconciliation?months=12` | 340 ms | 405 ms | 6 KB | yes |
| Onboarding | `/onboarding/status` | 30 ms | 44 ms | 0 KB | yes |
| All pages | `/integrations/health-summary` | 20 ms | 25 ms | 0 KB | yes |
| Settings | `/teams/{team}/audit-logs?limit=20&offset=0` | 16 ms | 21 ms | 0 KB | yes |
| CLI | `/jobs/?limit=50` | 21 ms | 27 ms | 20 KB | yes |
| Overview | `/analytics/cost/by-team?start=2026-11-17&end=2026-12-16` | 24 ms | 40 ms | 0 KB | yes |
| Overview | `/analytics/cost/by-team?start=2025-12-17&end=2026-12-16` | 24 ms | 30 ms | 0 KB | yes |
| Overview | `/analytics/cost/by-model?start=2026-11-17&end=2026-12-16` | 49 ms | 119 ms | 6 KB | yes |
| Overview | `/analytics/cost/by-model?start=2025-12-17&end=2026-12-16` | 513 ms | 695 ms | 6 KB | **no** |
| Analytics | `/costs/daily?start_date=2026-11-17&end_date=2026-12-16` | 20 ms | 26 ms | 1 KB | yes |
| Analytics | `/costs/daily?start_date=2025-12-17&end_date=2026-12-16` | 32 ms | 43 ms | 14 KB | yes |
| Analytics | `/costs/resources?start_date=2026-11-17&end_date=2026-12-16` | 59 ms | 111 ms | 14 KB | yes |
| Analytics | `/costs/resources?start_date=2025-12-17&end_date=2026-12-16` | 304 ms | 442 ms | 14 KB | yes |
| Forecasting | `/schedule/forecast?start_date=2026-11-17&end_date=2026-12-16&allow_empty=true` | 82 ms | 130 ms | 0 KB | yes |
| Forecasting | `/schedule/forecast?start_date=2025-12-17&end_date=2026-12-16&allow_empty=true` | 88 ms | 131 ms | 0 KB | yes |
| Opportunities | `/recommendations/?start_date=2026-11-17&end_date=2026-12-16` | 67 ms | 138 ms | 66 KB | yes |
| Opportunities | `/recommendations/?start_date=2025-12-17&end_date=2026-12-16` | 467 ms | 492 ms | 67 KB | yes |
| ROI | `/analytics/roi?start=2026-11-17&end=2026-12-16&include_anomalies=true` | 91 ms | 248 ms | 1 KB | yes |
| ROI | `/analytics/roi?start=2025-12-17&end=2026-12-16&include_anomalies=true` | 498 ms | 682 ms | 1 KB | **no** |
| Usage | `/billing/usage?from=2026-11-17&to=2026-12-16` | 22 ms | 30 ms | 0 KB | yes |
| Usage | `/billing/usage?from=2025-12-17&to=2026-12-16` | 22 ms | 25 ms | 0 KB | yes |

## Before

The same test on the same data before the change (20 requests for each address), where it missed the target or changed most:

| Request | Range | 95 % within, before | After |
|---|---|---:|---:|
| `/analytics/roi` | a year | 7,713 ms | 682 ms |
| `/costs/resources` | a year | 6,554 ms | 442 ms |
| `/schedule/forecast` | all history | 4,911 ms | 130 ms |
| Daily spend chart (`/costs/`, now `/costs/daily`) | a year | 2,480 ms, 4.5 MB | 43 ms, 14 KB |
| `/onboarding/status` | all history | 2,372 ms | 44 ms |
| `/analytics/cost/by-model` | a year | 954 ms | 695 ms |
| `/analytics/roi` | 30 days | 907 ms | 248 ms |
| `/anomalies` | 30 days | 877 ms | 241 ms |
| `/analytics/cost/by-team` | 30 days | 561 ms | 40 ms |
| `/recommendations/` | a year | refused (90 days at most) | 492 ms |

What changed:

- One index holds every column that the usage totals need, and replaces three others (migration 041). Summing a team's year went from 4.2 s to 0.15 s in PostgreSQL.
- Loading a team no longer loads all its jobs, members and keys with it.
- Idle waste is added up in the database, not in Python.
- The spend chart asks for one total per day, not for every row.

## What still misses

Two views of a whole year, ROI and cost by model, take about half a second (median) and up to 0.7 s when four people ask at once. Every view of 30 days, which is what the pages open with, stays far below the target. Daily rollup tables (HLX-112) would cut the rows behind a year from 490,000 to 18,000 and give these views room.

## What this does not show

- The API and the database ran on one laptop. Production has a network between them, other hardware, and 4 or 5 API processes instead of one.
- The laptop was in use and short of memory. Results of the year-long views varied between runs, from 0.5 s to 1.3 s.
- Only one of the 20 teams sent requests, and the generated data is evenly spread.
- Each address was requested repeatedly, so the data was already in memory. `/forecast/spend` is answered from its Redis cache.
- Only reads were measured, with no data arriving at the same time.
