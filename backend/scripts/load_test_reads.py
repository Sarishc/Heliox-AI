"""
Load test of the read endpoints behind the dashboard (HLX-111).

Fills an empty, migrated database with a year of data for 20 teams (50 GPU types each, about 10 million usage
rows) and times every read request the pages make, as a signed-in member of one of the teams.

    createdb heliox_load
    export DATABASE_URL=postgresql+psycopg2://postgres@localhost:5432/heliox_load RATE_LIMIT_MAX_REQUESTS=1000000
    alembic upgrade head
    uvicorn app.main:app --port 28000 &
    python scripts/load_test_reads.py seed
    python scripts/load_test_reads.py run > ../docs/performance/read-paths.md

It only works on this machine, with a database whose name ends in "_load".
"""

import argparse
import math
import os
import platform
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import httpx
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.models.base import Base  # noqa: E402,F401  (registers the models)
from app.models.team import Team  # noqa: E402
from app.models.billing import BillingPlan, SubscriptionStatus, TeamSubscription  # noqa: E402

API = os.environ.get("LOAD_API", "http://localhost:28000")
EMAIL, PASSWORD = "load@example.com", "LoadTest123!"
TEAMS, DAYS, GPU_TYPES, ENVIRONMENTS, PROJECTS, JOBS_PER_TEAM = 20, 365, 50, 3, 9, 5_000
TARGET_MS = 500

# One provider for each GPU type, as in a bill
GPU = "g, (ARRAY['aws','gcp','azure'])[1 + g % 3] AS provider, 'gpu-' || lpad(g::text, 2, '0') AS gpu"
SEED = {
    "cost_snapshots": f"""
        INSERT INTO cost_snapshots (id, team_id, date, provider, gpu_type, cost_usd)
        SELECT gen_random_uuid(), t.id, d::date, x.provider, x.gpu, round((200 + 800 * random())::numeric, 2)
        FROM teams t, generate_series(CURRENT_DATE - {DAYS - 1}, CURRENT_DATE, interval '1 day') d,
             (SELECT {GPU} FROM generate_series(1, {GPU_TYPES}) g) x""",
    "usage_snapshots": f"""
        INSERT INTO usage_snapshots
            (id, team_id, date, provider, gpu_type, environment, project, gpu_hours, allocated_gpu_hours)
        SELECT gen_random_uuid(), t.id, d::date, x.provider, x.gpu, (ARRAY['prod','staging','dev'])[e],
               'project-' || p, round((8 * random())::numeric, 6), 8 + round((8 * random())::numeric, 6)
        FROM teams t, generate_series(CURRENT_DATE - {DAYS - 1}, CURRENT_DATE, interval '1 day') d,
             (SELECT {GPU} FROM generate_series(1, {GPU_TYPES}) g) x,
             generate_series(1, {ENVIRONMENTS}) e, generate_series(1, {PROJECTS}) p""",
    "jobs": f"""
        INSERT INTO jobs (id, team_id, job_id, model_name, gpu_type, provider, start_time, end_time, status, created_at)
        SELECT gen_random_uuid(), t.id, 'job-' || n, 'model-' || n % 40, 'gpu-' || lpad((1 + n % 50)::text, 2, '0'),
               (ARRAY['aws','gcp','azure'])[1 + (1 + n % 50) % 3], s.at, s.at + interval '3 hours', 'completed', s.at
        FROM teams t, generate_series(1, {JOBS_PER_TEAM}) n,
             LATERAL (SELECT now() - n * interval '{DAYS * 24 * 60 // JOBS_PER_TEAM} minutes' AS at) s""",
}


def seed(engine) -> None:
    httpx.post(
        f"{API}/api/v1/auth/register", json={"email": EMAIL, "password": PASSWORD, "full_name": "Load Test"}
    ).raise_for_status()
    with Session(engine) as db:
        own = db.query(Team).one()
        db.add(
            TeamSubscription(
                team_id=own.id, stripe_customer_id="load", status=SubscriptionStatus.ACTIVE, plan=BillingPlan.GROWTH
            )
        )
        db.add_all(Team(name=f"Load team {n}") for n in range(1, TEAMS))
        db.commit()
    for table, sql in SEED.items():
        with engine.begin() as connection:
            started = time.perf_counter()
            rows = connection.execute(text(sql)).rowcount
        print(f"{table}: {rows:,} rows in {time.perf_counter() - started:.0f} s", file=sys.stderr)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.execute(text("VACUUM ANALYZE"))


def requests(team_id: str) -> list:
    """(page, path) for each read the pages make; 30 days is what they ask for first, a year the most they can."""
    end = date.today()
    month, year = end - timedelta(days=29), end - timedelta(days=DAYS - 1)
    found = [
        ("Overview", "/costs/kpis"),
        ("Overview", "/costs/top-models"),
        ("Overview", "/costs/top-teams"),
        ("Overview", "/recommendations/savings"),
        ("Overview", "/forecast/spend?horizon_days=7&allow_empty=true"),
        ("Alerts", "/anomalies?include_explain=true"),
        ("Budgets", "/budgets/status"),
        ("Reconciliation", "/reconciliation?months=12"),
        ("Onboarding", "/onboarding/status"),
        ("All pages", "/integrations/health-summary"),
        ("Settings", f"/teams/{team_id}/audit-logs?limit=20&offset=0"),
        ("CLI", "/jobs/?limit=50"),
    ]
    for page, path in (
        ("Overview", "/analytics/cost/by-team?start={}&end={}"),
        ("Overview", "/analytics/cost/by-model?start={}&end={}"),
        ("Analytics", "/costs/daily?start_date={}&end_date={}"),
        ("Analytics", "/costs/resources?start_date={}&end_date={}"),
        ("Forecasting", "/schedule/forecast?start_date={}&end_date={}&allow_empty=true"),
        ("Opportunities", "/recommendations/?start_date={}&end_date={}"),
        ("ROI", "/analytics/roi?start={}&end={}&include_anomalies=true"),
        ("Usage", "/billing/usage?from={}&to={}"),
    ):
        found += [(page, path.format(start, end)) for start in (month, year)]
    return found


def percentile(values: list, share: float) -> float:
    return sorted(values)[math.ceil(share * len(values)) - 1]


def run(engine, repeat: int, users: int) -> bool:
    limits = httpx.Limits(max_keepalive_connections=0)  # uvicorn may close an idle one just as it is reused
    with httpx.Client(base_url=f"{API}/api/v1", timeout=120, limits=limits) as client:
        client.post("/auth/login", data={"username": EMAIL, "password": PASSWORD}).raise_for_status()
        team_id = client.get("/me").raise_for_status().json()["team_id"]

        def timed(path: str) -> tuple:
            started = time.perf_counter()
            answer = client.get(path)
            return (time.perf_counter() - started) * 1000, answer

        results = []
        for page, path in requests(team_id):
            timed(path)  # the first request also warms PostgreSQL's cache
            with ThreadPoolExecutor(users) as pool:
                answers = list(pool.map(timed, [path] * repeat))
            times = [ms for ms, _ in answers]
            codes = {a.status_code for _, a in answers}
            results.append((page, path.replace(team_id, "{team}"), times, codes, len(answers[0][1].content)))
            print(f"{percentile(times, 0.95):7.0f} ms {sorted(codes)} {path}", file=sys.stderr)

    with engine.connect() as connection:
        rows = {t: connection.scalar(text(f"SELECT count(*) FROM {t}")) for t in SEED}
        version = connection.scalar(text("SHOW server_version"))
    print("# Speed of the read endpoints at scale\n")
    print(f"Written by `backend/scripts/load_test_reads.py` on {date.today()}.\n")
    print("- Data: " + ", ".join(f"{n:,} {t.replace('_', ' ')}" for t, n in rows.items()) + f", in {TEAMS} teams.")
    print(f"- Load: {repeat} requests for each address, {users} at a time, to one API process.")
    print(f"- Machine: {platform.system()} {platform.machine()}, {os.cpu_count()} cores, PostgreSQL {version}.")
    print(f"- Target: 95 of 100 requests answered within {TARGET_MS} ms.\n")
    print("| Page | Request | Median | 95 % within | Size | Target met |\n|---|---|---:|---:|---:|---|")
    good = True
    for page, path, times, codes, size in results:
        p95 = percentile(times, 0.95)
        met = p95 <= TARGET_MS and codes == {200}
        good &= met
        verdict = "yes" if met else "**no**" if codes == {200} else f"**error {sorted(codes)}**"
        print(f"| {page} | `{path}` | {percentile(times, 0.5):.0f} ms | {p95:.0f} ms | {size // 1024} KB | {verdict} |")
    return good


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["seed", "run"])
    parser.add_argument("--repeat", type=int, default=100)
    parser.add_argument("--users", type=int, default=4)
    args = parser.parse_args()
    database = create_engine(os.environ["DATABASE_URL"])
    if not (database.url.database or "").endswith("_load"):
        sys.exit('The database name must end in "_load".')
    if {database.url.host, httpx.URL(API).host} - {"localhost", "127.0.0.1"}:
        sys.exit("The database and the API must run on this machine.")
    if args.action == "seed":
        seed(database)
    elif not run(database, args.repeat, args.users):
        sys.exit(1)
