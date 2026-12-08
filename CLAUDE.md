# Heliox AI — notes for Claude

GPU cost visibility for ML teams. FastAPI + PostgreSQL + Redis + Celery (`backend/`), Next.js
(`apps/app`, API via the streaming proxy `apps/app/lib/api-proxy.ts`), GPU agent (`agent/`),
CLI (`cli/`), Helm chart (`charts/heliox`).

## Start here

- Current state: `docs/product-audit/` (feature matrix in `02`, readiness in `09`).
- Plan: `docs/roadmap/STEP-REGISTRY.json` (source of truth) and `MASTER-ROADMAP.md`.
- Working autonomously: `docs/automation/AUTONOMOUS-AGENT.md`.
- The ~68 root `*.md` status files are historical and often wrong; don't cite them as evidence.

## Hard rules

- Never merge PRs, enable auto-merge or push to `main`. Never deploy or publish (App Runner,
  Railway, Vercel, GHCR, Helm), and never re-enable or approve the deploy/publish workflows.
- Never weaken the `Protect main` ruleset (26575671): one independent approval, nine CI checks,
  no bypass.
- Never change Railway/production settings, secrets or data. Never set
  `LEGACY_AUTH_ENABLED=false`, configure a real Auth0 tenant, or enable
  `LEDGER_SHADOW_WORKER_ENABLED` in production. No cost-ledger Step 6G without explicit approval.
- Use disposable test databases only, never a developer's Compose/Colima database.
- Evidence over claims: report UNVERIFIED rather than guess.

## Testing

```bash
cd backend
export DATABASE_URL=sqlite:///:memory: REDIS_URL=redis://127.0.0.1:<port>/0 ENV=dev \
  SECRET_KEY=<32+ chars> STRIPE_SECRET_KEY=sk_test_dummy STRIPE_WEBHOOK_SECRET=whsec_dummy \
  ADMIN_API_KEY=test-admin INTEGRATIONS_ENCRYPTION_KEY=<fernet key> \
  HELIOX_MIGRATION_TEST_SERVER_URL=postgresql+psycopg2://postgres@127.0.0.1:<port>/postgres \
  HELIOX_REQUIRE_POSTGRES_TESTS=1
python -m pytest tests/ -q
```

Redis is required: the rate limiter fails closed with 503. Run the PostgreSQL server in UTC,
because the suite has a known time-zone dependence (HLX-011).
