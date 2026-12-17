"""HLX-111: what keeps the dashboard fast for a team with a lot of data."""

import uuid
from datetime import date, timedelta

from sqlalchemy import inspect, text

from app.models.team import Team


def test_loading_a_team_does_not_load_its_lists(db_session):
    db_session.add(Team(name=f"Team {uuid.uuid4().hex[:8]}"))
    db_session.commit()
    db_session.expunge_all()

    team = db_session.query(Team).first()

    assert {"jobs", "members", "api_keys", "integration_connections"} <= inspect(team).unloaded


def test_daily_costs_are_totals_per_day_of_the_own_team(pg_api):
    client, other = pg_api.signed_in("daily"), pg_api.signed_in("daily-other")
    today = date.today()
    for who, day, gpu, cost in (
        (client, today, "a100", 10.25),
        (client, today, "h100", 5.5),
        (client, today - timedelta(days=2), "a100", 7),
        (client, today - timedelta(days=9), "a100", 1000),  # outside the range
        (other, today, "a100", 500),
    ):
        row = {"date": str(day), "provider": "aws", "gpu_type": gpu, "cost_usd": cost}
        assert who.post("/api/v1/costs/", json=row).status_code == 201

    answer = client.get("/api/v1/costs/daily", params={"start_date": str(today - timedelta(days=6)), "end_date": today})

    assert answer.status_code == 200, answer.text
    assert answer.json() == [
        {"date": str(today - timedelta(days=2)), "cost_usd": 7.0},
        {"date": str(today), "cost_usd": 15.75},
    ]
    assert pg_api.anonymous().get("/api/v1/costs/daily", params={"start_date": today, "end_date": today}).is_error


def test_usage_totals_are_read_from_the_index_alone(pg_api_engine):
    sql = text(
        "EXPLAIN SELECT date, provider, gpu_type, sum(gpu_hours), sum(allocated_gpu_hours) FROM usage_snapshots "
        "WHERE team_id = :team AND date >= '2026-01-01' GROUP BY date, provider, gpu_type"
    )
    with pg_api_engine.connect() as connection:
        connection.execute(text("SET LOCAL enable_seqscan = off"))
        connection.execute(text("SET LOCAL enable_bitmapscan = off"))
        plan = "\n".join(connection.scalars(sql, {"team": uuid.uuid4()}))
    assert "Index Only Scan using ix_usage_snapshots_team_date_gpu_hours" in plan


def test_recommendations_cover_up_to_a_year(pg_api):
    client, today = pg_api.signed_in("year"), date.today()
    for days, status in ((365, 200), (366, 200), (367, 400)):
        params = {"start_date": str(today - timedelta(days=days)), "end_date": str(today)}
        assert client.get("/api/v1/recommendations/", params=params).status_code == status
