"""HLX-111: what keeps the dashboard fast for a team with a lot of data."""

import uuid
from datetime import date, datetime, time, timedelta

from sqlalchemy import inspect, text

from app.models.cost import CostSnapshot, UsageSnapshot
from app.models.job import Job
from app.models.team import Team
from app.services.gpu_cost_attribution import attribute_cost_by_model, measure_idle_waste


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
    backwards = client.get("/api/v1/costs/daily", params={"start_date": today, "end_date": today - timedelta(days=1)})
    assert backwards.status_code == 400
    assert pg_api.anonymous().get("/api/v1/costs/daily", params={"start_date": today, "end_date": today}).is_error


def test_names_match_whatever_their_case_and_spacing(db_session):
    team, today = Team(name=f"Team {uuid.uuid4().hex[:8]}"), date.today()
    db_session.add(team)
    db_session.flush()
    start = datetime.combine(today, time(1))
    db_session.add_all(
        [
            CostSnapshot(team_id=team.id, date=today, provider="AWS", gpu_type="A100\t", cost_usd=60),
            CostSnapshot(team_id=team.id, date=today, provider="aws", gpu_type=" a100", cost_usd=40),
            UsageSnapshot(
                team_id=team.id, date=today, provider="aws ", gpu_type="a100\n", gpu_hours=3, allocated_gpu_hours=4
            ),
            Job(
                team_id=team.id,
                job_id="j",
                model_name="m",
                provider="Aws",
                gpu_type="a100",
                start_time=start,
                end_time=start + timedelta(hours=1),
                status="completed",
            ),
        ]
    )
    db_session.flush()

    (group,) = measure_idle_waste(db_session, team.id, today, today).groups
    assert (group.provider, group.gpu_type, group.cost_usd, group.idle_waste_usd) == ("aws", "a100", 100, 25)
    later = start + timedelta(days=1)
    assert attribute_cost_by_model(db_session, team.id, today, today, now=later).unattributed_usd == 0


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
