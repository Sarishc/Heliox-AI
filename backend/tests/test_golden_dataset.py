"""
HLX-085: one small dataset whose every dashboard figure was worked out by hand.

The arithmetic is written next to each expected value, so a failure means the product's number
changed. If the change is intended, redo the arithmetic here: never paste the new output.

"Today" is 10 March 2026. Daily spend, USD:

    aws/a100   Mar 1-10   100, 110, 120, ... 190     = 1450
    aws/h100   Mar 4-10   40, 60, 40, 60, 40, 60, 40 =  340
    gcp/t4     Feb 1 and Feb 28 (both ends of last month)  300 + 700 = 1000
    gcp/t4     Jan 31 (the day before last month)          50

Another team has much larger figures on the same days; none of them may appear.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.core.db import get_db
from app.main import app
from app.models.cost import CostSnapshot, UsageSnapshot
from app.models.job import Job
from app.models.team import Team
from app.models.team_api_key import TeamAPIKey

TODAY = date(2026, 3, 10)
MARCH = {"start": "2026-03-01", "end": "2026-03-10"}


def _mar(day: int, hour: int = 0) -> datetime:
    return datetime(2026, 3, day) + timedelta(hours=hour)


# (day, provider, gpu_type, usd)
COSTS = [
    *[(date(2026, 3, 1 + i), "aws", "a100", 100 + 10 * i) for i in range(10)],
    *[(date(2026, 3, 4 + i), "aws", "h100", 40 if i % 2 == 0 else 60) for i in range(7)],
    (date(2026, 2, 1), "gcp", "t4", 300),
    (date(2026, 2, 28), "gcp", "t4", 700),
    (date(2026, 1, 31), "gcp", "t4", 50),
]

# (job, model, provider, gpu_type, start, end)
JOBS = [
    ("golden-1", "llama", "aws", "a100", _mar(1, 18), _mar(2, 6)),  # crosses midnight: 6 h on each day
    ("golden-2", "bert", "aws", "a100", _mar(1, 0), _mar(1, 2)),  # 2 h
    ("golden-3", "bert", "aws", "a100", _mar(2, 6), _mar(3, 0)),  # 18 h
    ("golden-4", "gpt", "aws", "h100", _mar(4, 0), _mar(4, 10)),  # 10 h
    ("golden-5", "vit", "gcp", "h100", _mar(4, 0), _mar(4, 8)),  # 8 h, and no spend on gcp/h100
]

# (day, gpu_type, busy GPU-hours, allocated GPU-hours), all on aws
USAGE = [
    (date(2026, 3, 1), "a100", 6, 24),
    (date(2026, 3, 2), "a100", 18, 24),
    (date(2026, 3, 3), "a100", 30, 24),  # more busy than allocated: counts as fully busy, not as negative waste
    (date(2026, 3, 4), "h100", 12, 48),
]


def _add_team(db, name: str, key: str, scale: int = 1) -> None:
    team = Team(name=name)
    db.add(team)
    db.flush()
    db.add(TeamAPIKey(team_id=team.id, key_name="golden", key_hash=TeamAPIKey.hash_key(key), is_active=True))
    for day, provider, gpu_type, usd in COSTS:
        db.add(
            CostSnapshot(team_id=team.id, date=day, provider=provider, gpu_type=gpu_type, cost_usd=Decimal(usd * scale))
        )
    for job_id, model, provider, gpu_type, start, end in JOBS:
        db.add(
            Job(
                job_id=f"{name}-{job_id}",
                team_id=team.id,
                model_name=model,
                provider=provider,
                gpu_type=gpu_type,
                start_time=start,
                end_time=end,
                status="completed",
            )
        )
    for day, gpu_type, busy, allocated in USAGE:
        db.add(
            UsageSnapshot(
                team_id=team.id,
                date=day,
                provider="aws",
                gpu_type=gpu_type,
                gpu_hours=Decimal(busy),
                allocated_gpu_hours=Decimal(allocated * scale),
            )
        )


@pytest.fixture
def get(db_session, monkeypatch):
    """GET as the golden team, with today fixed and no forecast cache."""

    class FixedDate(date):
        @classmethod
        def today(cls):
            return TODAY

    monkeypatch.setattr("app.api.routes.costs.date", FixedDate)
    monkeypatch.setattr("app.api.routes.forecast.get_redis_client", lambda: None)

    _add_team(db_session, "Golden", "golden-key")
    _add_team(db_session, "Someone else", "other-key", scale=1000)
    db_session.commit()

    app.dependency_overrides[get_db] = lambda: db_session
    client = TestClient(app)

    def _get(path: str, **params):
        response = client.get(f"/api/v1{path}", params=params, headers={"X-API-Key": "golden-key"})
        assert response.status_code == 200, response.text
        return response.json()

    try:
        yield _get
    finally:
        app.dependency_overrides.pop(get_db, None)


def _components(metric: dict) -> dict:
    return {component["name"]: component["value"] for component in metric["explanation"]["components"]}


def test_every_figure_matches_the_hand_computed_one(get):
    # ── KPIs ──────────────────────────────────────────────────────────────────
    kpis = {kpi["label"]: kpi for kpi in get("/costs/kpis")}
    assert set(kpis) == {"GPU Spend (MTD)", "Active GPU Types", "Total Spend (All Time)"}
    assert kpis["GPU Spend (MTD)"]["value"] == 1790  # 1450 + 340
    # The first 10 days of each month: Feb 28 and Jan 31 are outside the comparison
    assert kpis["GPU Spend (MTD)"]["change"] == 496.7  # (1790 - 300) / 300
    assert kpis["Active GPU Types"]["value"] == 2  # a100 and h100; t4 was last month
    assert kpis["Total Spend (All Time)"]["value"] == 2840  # 1790 + 1000 + 50

    # ── Idle waste: cost x (1 - busy / allocated) on each measured day ────────
    waste = get("/analytics/idle-waste", **MARCH)
    # Mar 1: 100 x 18/24 = 75 | Mar 2: 110 x 6/24 = 27.50 | Mar 3: 0 | Mar 4 h100: 40 x 36/48 = 30
    assert waste["value"] == 132.5
    assert _components(waste) == {
        "idle_waste": 132.5,
        "allocated_gpu_hours": 120,  # 24 + 24 + 24 + 48
        "busy_gpu_hours": 60,  # 6 + 18 + 24 (capped) + 12
        "measured_cost": 370,  # 100 + 110 + 120 + 40
        "unmeasured_cost": 1420,  # 1790 - 370: no agent data, so not called idle
    }
    summary = get("/analytics/savings/summary", **MARCH)
    assert (summary["total_spend_usd"], summary["estimated_idle_waste_usd"]) == (1790, 132.5)

    # ── Attribution: each day's spend split by GPU-hours on that GPU type ─────
    by_model = get("/analytics/cost/by-model", include_explain=True, **MARCH)
    rows = {
        row["model_name"]: (row["total_cost_usd"], row["job_count"], row["runtime_share"]) for row in by_model["items"]
    }
    assert rows == {
        # 50 GPU-hours in all: llama 12, bert 20, gpt 10, vit 8
        "llama": (102.5, 1, 0.24),  # Mar 1: 100 x 6/8 = 75 | Mar 2: 110 x 6/24 = 27.50
        "bert": (107.5, 2, 0.4),  # Mar 1: 100 x 2/8 = 25 | Mar 2: 110 x 18/24 = 82.50
        "gpt": (40, 1, 0.2),  # the only h100 job on Mar 4
        "vit": (0, 1, 0.16),  # ran on gcp, where nothing was spent on h100
    }
    assert by_model["explain"]["value"] == 250  # 102.50 + 107.50 + 40
    assert _components(by_model["explain"]) == {
        "total_cost": 1790,
        "unattributed_cost": 1540,  # 1790 - 250
        "total_gpu_hours": 50,
    }

    # ── Forecast: last week's average plus the trend, per day ahead ───────────
    steady = get("/forecast/spend", provider="aws", gpu_type="a100", horizon_days=3)
    assert steady["forecast_method"] == "moving_average"
    assert [point["value"] for point in steady["historical"]] == [100, 110, 120, 130, 140, 150, 160, 170, 180, 190]
    # Spend rises by exactly 10 a day: 190 + 10, + 20, + 30. No day strayed from that line, so the band has no width
    assert [point["date"] for point in steady["forecast"]] == ["2026-03-11", "2026-03-12", "2026-03-13"]
    for field in ("value", "lower_bound", "upper_bound"):
        assert [point[field] for point in steady["forecast"]] == pytest.approx([200, 210, 220]), field

    uneven = get("/forecast/spend", provider="aws", gpu_type="h100", horizon_days=2)
    # 40, 60, ... 40 is symmetric, so the trend is 0 and the forecast is the week's average, 340 / 7 = 48.5714.
    # Mar 7-10 against the average of the days before: 60 - 46.6667, 40 - 50, 60 - 48, 40 - 50.
    # Root mean square: sqrt((177.7778 + 100 + 144 + 100) / 4) = 11.4212
    # Band = 1.96 x 11.4212 x sqrt(1 + days ahead / 7) = 23.9312, then 25.3829
    assert [point["value"] for point in uneven["forecast"]] == pytest.approx([48.5714, 48.5714], abs=1e-3)
    assert [point["lower_bound"] for point in uneven["forecast"]] == pytest.approx([24.6402, 23.1885], abs=1e-3)
    assert [point["upper_bound"] for point in uneven["forecast"]] == pytest.approx([72.5026, 73.9543], abs=1e-3)
