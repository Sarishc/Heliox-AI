# Heliox — GPU cost visibility for ML teams

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/heliox-card-dark.jpg" />
  <img src="docs/assets/heliox-card-light.jpg" width="100%" alt="Heliox AI dashboard in public demo mode with sample data: GPU spend, trends and forecasting." />
</picture>

**[Open the live demo](https://heliox-ai.vercel.app)** (demo mode, sample data) · [Architecture](ARCHITECTURE.md) · [Walkthrough](#walkthrough) · [How cost is calculated](#how-heliox-calculates-cost)

ML teams pay for GPUs by the hour but rarely know which model, team or job used them, or how much of that time the GPUs sat idle. Heliox measures busy vs. allocated GPU-hours with a Kubernetes agent, joins that with AWS, GCP and Azure billing, and attributes every dollar. Spend without agent data is reported as *unmeasured*, never silently estimated. Think Kubecost, but built specifically for ML workloads.

- Real-time GPU utilization and cost per job, per model, per team
- Anomaly detection and budget guardrails with Slack alerts
- Cost forecasting using your actual workload patterns
- One-line agent deploy via Kubernetes DaemonSet
- Multi-cloud: AWS Cost Explorer, GCP BigQuery Billing, Azure Cost Management

## Status

| | |
| :-- | :-- |
| **Live** | [heliox-ai.vercel.app](https://heliox-ai.vercel.app) serves the product UI with sign-in and a demo mode that uses bundled sample data, not customer data |
| **CI** | Lint, type check, unit tests, integration tests, frontend build, GPU agent and dependency scan run on every push ([Actions](https://github.com/Sarishc/Heliox-AI/actions)) |
| **Tests** | Python suites in `backend/tests`, `agent/tests` and `cli/tests`; Playwright end-to-end tests in `apps/app/e2e` |
| **Infrastructure** | Terraform modules (ECS Fargate, RDS, ElastiCache) and a Helm chart linted in CI. Production and artifact releases are manual and need explicit approval |
| **Limitations** | Cloud billing connectors need your own cloud credentials. Demo mode shows bundled sample data only |

<a name="walkthrough"></a>
<details>
<summary><b>Walkthrough</b>: overview, forecasts, analytics and optimization (local build, bundled demo data)</summary>
<br />

<img src="docs/assets/heliox-tour.gif" width="100%" alt="Animated tour of Heliox: executive overview, 14- and 30-day GPU spend forecasts, cost analytics and optimization opportunities, using the bundled demo dataset." />

</details>

## Tech Stack

- **Backend**: FastAPI (Python 3.11), PostgreSQL 15, Redis 7, SQLAlchemy 2.0, Alembic
- **Frontend**: Next.js (apps/app/)
- **Infrastructure**: Terraform for AWS (ECS Fargate, RDS, ElastiCache), Helm chart for Kubernetes, Docker Compose for local development

## Project Structure

```
heliox/
├── apps/
│   └── app/                    # Product frontend (Next.js)
├── backend/
│   ├── app/
│   │   ├── main.py             # FastAPI application entry point
│   │   ├── api/routes/         # All API route handlers (36 modules)
│   │   ├── models/             # SQLAlchemy ORM models
│   │   ├── schemas/            # Pydantic request/response schemas
│   │   ├── crud/               # Database access layer
│   │   ├── auth/               # Authentication, RBAC, brute-force protection
│   │   ├── core/               # Config, DB, Redis, rate limiting
│   │   ├── integrations/       # AWS, GCP, Azure cost provider integrations
│   │   └── services/           # Business logic (email, reports, forecasting)
│   ├── alembic/                # Database migrations
│   ├── tests/                  # Test suite
│   └── Dockerfile
├── agent/                      # Kubernetes DaemonSet cost agent (NVML)
├── terraform/                  # AWS infrastructure (ECS, RDS, ElastiCache, ALB)
└── docker-compose.yml
```

## Quick Start

```bash
docker compose up -d --build
docker compose exec api alembic upgrade head
```

The API is then on `http://localhost:8000` (docs at `/docs`). To create an account and an API key,
send data with `curl` or the agent, and see it on the dashboard, follow
[`docs/QUICKSTART.md`](docs/QUICKSTART.md). Its commands run in CI on every pull request.

Older status reports, audits and guides are in [`docs/archive/`](docs/archive/); they may be out of date.

## How Heliox Calculates Cost

Heliox computes spend and efficiency metrics from three sources:

- **Cost snapshots** (`cost_snapshots`): daily provider/GPU costs ingested from AWS Cost Explorer, GCP BigQuery Billing, or Azure Cost Management.
- **Usage snapshots** (`usage_snapshots`): busy GPU-hours (`gpu_hours`) and powered GPU-hours (`allocated_gpu_hours`) from the DaemonSet agent or manual ingest.
- **Job metadata** (`jobs`): optional per-job attribution for model name, team, environment.

Key formulas (all computed in `backend/app/services/gpu_cost_attribution.py`, so the dashboard, reports, recommendations, optimizer and assistant agree):
- **Total spend**: `sum(cost_usd)` across the selected date window.
- **GPU names**: bills, the agent and jobs name the same GPU differently (`p5.48xlarge`, `NVIDIA H100 80GB HBM3`, `H100`). They are matched under one name (`h100`); see `backend/app/core/gpu_names.py`.
- **Idle waste**: per `(day, provider, gpu_type)` with agent data, `cost_usd * (1 - busy_gpu_hours / allocated_gpu_hours)`. Spend without agent data is reported as *unmeasured*, not idle, and lowers the metric's confidence.
- **Cost per model**: each `(day, provider, gpu_type)`'s spend is split between models by the job GPU-seconds (seconds run × `gpu_count`, or 1 when a job doesn't report it) overlapping that day on the same provider and GPU type (jobs spanning midnight are split). Spend with no matching jobs is *unattributed*, so models + unattributed = total spend.

Each major endpoint supports `?include_explain=true` to return the formula, inputs, assumptions, and confidence level alongside the result.

## Running Locally

```bash
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# Requires Postgres + Redis (fastest via Docker):
docker-compose up -d postgres redis

export DATABASE_URL="postgresql+psycopg2://heliox:heliox_password@localhost:5432/heliox_db"
export REDIS_URL="redis://localhost:6379/0"
export SECRET_KEY="dev-secret-key-change-in-production"

alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

## Database Migrations

```bash
# Create a migration from model changes
alembic revision --autogenerate -m "description"

# Apply all pending migrations
alembic upgrade head

# Roll back one step
alembic downgrade -1
```

## Testing

```bash
cd backend
PYTHONPATH=. pytest tests/ -v
```

## Configuration

See [`backend/.env.example`](backend/.env.example) for all environment variables.
`REDIS_URL` and `DATABASE_URL` are required — no defaults. The app will refuse to start without them.

## Security

- Redis required for rate limiting, brute-force protection, and JWT blacklisting — no silent fallbacks
- httpOnly cookie auth with token blacklisting on logout
- RBAC (owner / admin / member) enforced at route level
- All integration credentials encrypted at rest (AES-256-GCM)

## Deployment

Infrastructure is in `terraform/`. The stack deploys to AWS: ECS Fargate + RDS PostgreSQL + ElastiCache Redis + ALB + Route53.

```bash
cd terraform
terraform init
terraform apply
```

## License

Heliox is available under the [MIT License](LICENSE).
