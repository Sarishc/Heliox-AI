"""Every headline figure, end to end, against totals worked out here without the app's own code.

A client signs up, connects the GPU agent on three nodes, imports a bill that names machines the way
AWS and Google do ("p5.48xlarge", "Nvidia Tesla A100 GPU"), and sends jobs that name the GPU a third
way. 30 days, with known hours and prices, so each expected figure is plain arithmetic.
"""

import sys
from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agent"))
import heliox_agent as agent  # noqa: E402

TODAY = datetime.now(timezone.utc).date()
DAYS = [TODAY - timedelta(days=n) for n in range(1, 30)]  # finished days inside a 30-day window
# node: (provider, name the driver reports, GPUs, $ per GPU-hour, name on the bill, busy share of the time)
NODES = {
    "h100": ("aws", "NVIDIA H100 80GB HBM3", 8, 4.00, "p5.48xlarge", 0.80),
    "a10g": ("aws", "NVIDIA A10G", 4, 1.00, "g5.12xlarge", 0.25),
    "a100": ("gcp", "NVIDIA A100-SXM4-40GB", 4, 3.00, "Nvidia Tesla A100 GPU", 0.50),
}
OTHER_COST = 20.0  # a day, on machines without a GPU
# (model, project, GPU as the user types it, node, GPUs, hours a day)
JOBS = [
    ("llama-70b", "search", "H100", "h100", 6, 20.0),
    ("ranker", "ads", "h100", "h100", 2, 10.0),
    ("embedder", "search", "a10g", "a10g", 1, 6.0),
    ("vision", None, "Nvidia A100", "a100", 4, 12.0),
]


class Nvml:
    """The driver, as the agent sees it."""

    def __init__(self, name, count, busy):
        self.name, self.count, self.busy = name, count, busy

    def nvmlDeviceGetCount(self):
        return self.count

    def nvmlDeviceGetHandleByIndex(self, i):
        return i

    def nvmlDeviceGetName(self, handle):
        return self.name.encode()

    def nvmlDeviceGetUtilizationRates(self, handle):
        return type("Rates", (), {"gpu": self.busy * 100})


def daily_cost(node):
    _, _, count, price, _, _ = NODES[node]
    return count * 24 * price


def job_costs(key):
    """Each day's bill shared by GPU-hours among the jobs on that GPU type."""
    hours = defaultdict(float)
    for *_, node, gpus, length in JOBS:
        hours[node] += gpus * length
    costs = defaultdict(float)
    for job in JOBS:
        *_, node, gpus, length = job
        costs[key(job)] += daily_cost(node) * gpus * length / hours[node] * len(DAYS)
    return dict(costs)


@pytest.fixture
def client(pg_api):
    client = pg_api.signed_in("accuracy")
    with pg_api.session() as db:
        from app.models.user import User

        db.query(User).filter(User.email == client.email).update({"email_verified": True})
        db.commit()
    welcome = client.post("/api/v1/onboarding/welcome", json={"team_name": "Accuracy", "key_name": "agent"})
    assert welcome.status_code in (200, 201), welcome.text
    key = {"X-API-Key": welcome.json()["api_key"]}
    api = pg_api.anonymous()

    for node, (provider, name, count, _, billed_as, busy) in NODES.items():
        reader = agent.NvmlReader(Nvml(name, count, busy))
        for day in DAYS:
            for half in (6, 18):
                samples = agent.IntervalAccumulator()
                samples.add(reader.read())
                stamp = datetime.combine(day, time(half), timezone.utc)
                payload = agent.build_usage_payload(samples.flush(12 * 3600), provider, {"node": node}, stamp)
                sent = api.post("/api/v1/ingest/usage", json=payload, headers=key)
                assert sent.status_code == 200, sent.text
        bill = [
            {"date": str(day), "provider": provider, "gpu_type": billed_as, "cost_usd": daily_cost(node)}
            for day in DAYS
        ]
        sent = api.post("/api/v1/ingest/cost", json={"records": bill}, headers=key)
        assert sent.status_code == 200 and sent.json()["result"]["failed"] == 0, sent.text
    other = [{"date": str(day), "provider": "aws", "gpu_type": "ec2", "cost_usd": OTHER_COST} for day in DAYS]
    assert api.post("/api/v1/ingest/cost", json={"records": other}, headers=key).status_code == 200

    jobs = [
        {
            "job_id": f"run-{n}-{day}",
            "model_name": model,
            "gpu_type": gpu,
            "provider": NODES[node][0].upper(),
            "gpu_count": gpus,
            "status": "completed",
            "start_time": f"{day}T01:00:00Z",
            "end_time": (datetime.combine(day, time(1)) + timedelta(hours=length)).isoformat() + "Z",
            **({"project": project} if project else {}),
        }
        for n, (model, project, gpu, node, gpus, length) in enumerate(JOBS)
        for day in DAYS
    ]
    for expected in ({"inserted": len(jobs), "updated": 0}, {"inserted": 0, "updated": len(jobs)}):  # a retry
        sent = api.post("/api/v1/ingest/jobs", json={"jobs": jobs}, headers=key)
        assert sent.status_code == 200, sent.text
        assert sent.json()["result"] == {**expected, "total": len(jobs)}
    return client


def get(client, path, **params):
    answer = client.get(f"/api/v1{path}", params=params)
    assert answer.status_code == 200, answer.text
    return answer.json()


def test_every_figure(client):
    window = {"start_date": str(TODAY - timedelta(days=29)), "end_date": str(TODAY)}
    span = {"start": window["start_date"], "end": window["end_date"]}
    per_day = sum(daily_cost(node) for node in NODES) + OTHER_COST
    total = per_day * len(DAYS)
    near = lambda value: pytest.approx(value, abs=0.05)  # noqa: E731

    # What was spent
    kpis = {k["label"]: k["value"] for k in get(client, "/costs/kpis")}
    this_month = [day for day in DAYS if (day.year, day.month) == (TODAY.year, TODAY.month)]
    assert kpis["Total Spend (All Time)"] == near(total)
    assert kpis["GPU Spend (MTD)"] == near(per_day * len(this_month))
    assert kpis["Active GPU Types"] == (len(NODES) if this_month else 0)
    daily = get(client, "/costs/daily", **window)
    assert {d["date"]: d["cost_usd"] for d in daily} == {str(day): near(per_day) for day in DAYS}

    by_gpu = get(client, "/costs/daily-by-gpu", **window)
    assert {(d["date"], d["gpu_type"]): d["cost_usd"] for d in by_gpu} == {
        (str(day), gpu): near(cost)
        for day in DAYS
        for gpu, cost in {
            **{node: daily_cost(node) for node in NODES},
            "ec2": OTHER_COST,
        }.items()
    }

    # Utilisation and idle waste, per GPU type
    rows = {r["gpu_type"]: r for r in get(client, "/costs/resources", **window)["resources"]}
    assert set(rows) == {*NODES, "ec2"}
    idle_total = 0.0
    for node, (_, _, count, _, _, busy) in NODES.items():
        cost = daily_cost(node) * len(DAYS)
        idle_total += cost * (1 - busy)
        assert rows[node]["cost_usd"] == near(cost)
        assert rows[node]["allocated_gpu_hours"] == near(count * 24 * len(DAYS))
        assert rows[node]["utilization_percent"] == near(busy * 100)
        assert rows[node]["idle_waste_usd"] == near(cost * (1 - busy))
    assert rows["ec2"]["utilization_percent"] is None and rows["ec2"]["idle_waste_usd"] == 0
    waste = get(client, "/analytics/idle-waste", **span)
    assert waste["value"] == near(idle_total)
    summary = get(client, "/costs/resources", **window)["summary"]
    assert summary["idle_waste_usd"] == near(idle_total)
    hours = {node: spec[2] * 24 for node, spec in NODES.items()}
    busy_hours = sum(hours[node] * spec[5] for node, spec in NODES.items())
    assert summary["utilization_percent"] == pytest.approx(busy_hours / sum(hours.values()) * 100, abs=0.1)

    # Who spent it
    by_model = {m["model_name"]: m["total_cost_usd"] for m in get(client, "/analytics/cost/by-model", **span)}
    assert by_model == {model: near(cost) for model, cost in job_costs(lambda job: job[0]).items()}
    by_project = {p["project"]: p["cost"] for p in get(client, "/costs/top-projects")}
    assert by_project == {project: near(cost) for project, cost in job_costs(lambda job: job[1]).items()}
    one_day = {"start_date": str(DAYS[3]), "end_date": str(DAYS[3])}
    on_that_day = {p["project"]: p["cost"] for p in get(client, "/costs/top-projects", **one_day)}
    assert on_that_day == {project: near(cost / len(DAYS)) for project, cost in job_costs(lambda job: job[1]).items()}

    # What comes next: spend was the same every day, so it stays the same
    forecast = get(client, "/forecast/spend", horizon_days=30)["forecast"]
    assert forecast[0]["date"] == str(TODAY)
    assert [p["value"] for p in forecast] == [near(per_day)] * 30
    runway = get(client, "/finance/runway", budget_usd_monthly=per_day * 15)
    assert runway["monthly_burn"] == near(per_day * 30) and runway["runway_days"] == 15

    # The savings advice is priced from the same measured waste
    advice = get(client, "/recommendations/", **window)["recommendations"]
    idle = {r["evidence"]["gpu_type"]: r["estimated_savings_usd"] for r in advice if r["type"] == "idle_gpu"}
    assert idle, "no idle GPU was found"
    for node, savings in idle.items():
        assert savings <= daily_cost(node) * len(DAYS) * (1 - NODES[node][5]) + 0.05
