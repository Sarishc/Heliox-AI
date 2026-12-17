# Speed of the read endpoints at scale

Written by `backend/scripts/load_test_reads.py` on 2026-12-16.

- Data: 365,000 cost snapshots, 9,855,000 usage snapshots, 100,000 jobs, in 20 teams.
- Load: 40 requests for each address, 4 at a time, to one API process.
- Machine: Darwin arm64, 8 cores, PostgreSQL 15.20 (Homebrew).
- Target: 95 of 100 requests answered within 500 ms.

| Page | Request | Median | 95 % within | Size | Target met |
|---|---|---:|---:|---:|---|
| Overview | `/costs/kpis` | 24 ms | 47 ms | 0 KB | yes |
| Overview | `/costs/top-models` | 56 ms | 107 ms | 1 KB | yes |
| Overview | `/costs/top-teams` | 18 ms | 20 ms | 0 KB | yes |
| Overview | `/recommendations/savings` | 21 ms | 23 ms | 0 KB | yes |
| Overview | `/forecast/spend?horizon_days=7&allow_empty=true` | 20 ms | 24 ms | 14 KB | yes |
| Alerts | `/anomalies?include_explain=true` | 109 ms | 170 ms | 26 KB | yes |
| Budgets | `/budgets/status` | 19 ms | 21 ms | 0 KB | yes |
| Reconciliation | `/reconciliation?months=12` | 289 ms | 359 ms | 6 KB | yes |
| Onboarding | `/onboarding/status` | 25 ms | 45 ms | 0 KB | yes |
| All pages | `/integrations/health-summary` | 19 ms | 21 ms | 0 KB | yes |
| Settings | `/teams/{team}/audit-logs?limit=20&offset=0` | 15 ms | 16 ms | 0 KB | yes |
| CLI | `/jobs/?limit=50` | 20 ms | 84 ms | 20 KB | yes |
| Overview | `/analytics/cost/by-team?start=2026-11-17&end=2026-12-16` | 22 ms | 41 ms | 0 KB | yes |
| Overview | `/analytics/cost/by-team?start=2025-12-17&end=2026-12-16` | 21 ms | 27 ms | 0 KB | yes |
| Overview | `/analytics/cost/by-model?start=2026-11-17&end=2026-12-16` | 45 ms | 110 ms | 6 KB | yes |
| Overview | `/analytics/cost/by-model?start=2025-12-17&end=2026-12-16` | 458 ms | 471 ms | 6 KB | yes |
| Analytics | `/costs/daily?start_date=2026-11-17&end_date=2026-12-16` | 20 ms | 24 ms | 1 KB | yes |
| Analytics | `/costs/daily?start_date=2025-12-17&end_date=2026-12-16` | 28 ms | 33 ms | 14 KB | yes |
| Analytics | `/costs/resources?start_date=2026-11-17&end_date=2026-12-16` | 54 ms | 118 ms | 14 KB | yes |
| Analytics | `/costs/resources?start_date=2025-12-17&end_date=2026-12-16` | 238 ms | 280 ms | 14 KB | yes |
| Forecasting | `/schedule/forecast?start_date=2026-11-17&end_date=2026-12-16&allow_empty=true` | 74 ms | 109 ms | 0 KB | yes |
| Forecasting | `/schedule/forecast?start_date=2025-12-17&end_date=2026-12-16&allow_empty=true` | 75 ms | 155 ms | 0 KB | yes |
| Opportunities | `/recommendations/?start_date=2026-11-17&end_date=2026-12-16` | 64 ms | 80 ms | 66 KB | yes |
| Opportunities | `/recommendations/?start_date=2025-12-17&end_date=2026-12-16` | 457 ms | 469 ms | 67 KB | yes |
| ROI | `/analytics/roi?start=2026-11-17&end=2026-12-16&include_anomalies=true` | 80 ms | 141 ms | 1 KB | yes |
| ROI | `/analytics/roi?start=2025-12-17&end=2026-12-16&include_anomalies=true` | 468 ms | 491 ms | 1 KB | yes |
| Usage | `/billing/usage?from=2026-11-17&to=2026-12-16` | 22 ms | 23 ms | 0 KB | yes |
| Usage | `/billing/usage?from=2025-12-17&to=2026-12-16` | 21 ms | 23 ms | 0 KB | yes |

## Before

The same test on the same data before the change (20 requests for each address), where it missed the target or changed most:

| Request | Range | 95 % within, before | After |
|---|---|---:|---:|
| `/analytics/roi` | a year | 7,713 ms | 491 ms |
| `/costs/resources` | a year | 6,554 ms | 280 ms |
| `/schedule/forecast` | all history | 4,911 ms | 155 ms |
| Daily spend chart (`/costs/`, now `/costs/daily`) | a year | 2,480 ms, 4.5 MB | 33 ms, 14 KB |
| `/onboarding/status` | all history | 2,372 ms | 45 ms |
| `/analytics/cost/by-model` | a year | 954 ms | 471 ms |
| `/analytics/roi` | 30 days | 907 ms | 141 ms |
| `/anomalies` | 30 days | 877 ms | 170 ms |
| `/analytics/cost/by-team` | 30 days | 561 ms | 41 ms |
| `/recommendations/` | a year | refused (90 days at most) | 469 ms |

What changed:

- One index holds every column that the usage totals need, and replaces three others (migration 041). Summing a team's year went from 4.2 s to 0.15 s in PostgreSQL.
- Loading a team no longer loads all its jobs, members and keys with it.
- Idle waste is added up in the database, not in Python.
- The spend chart asks for one total per day, not for every row.

## What this does not show

- The API and the database ran on one laptop. Production has a network between them and other hardware.
- Each address was requested repeatedly, so the data was already in memory. `/forecast/spend` is answered from its Redis cache.
- Only reads were measured, with no data arriving at the same time.
