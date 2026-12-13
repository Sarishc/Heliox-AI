"""HLX-089: realized savings for applied recommendations, in the customer's own numbers.

Applying a recommendation records the affected GPU group's baseline (average daily cost over the
14 days before). Afterwards, realized savings = (baseline - average actual daily cost) x days
observed, over at most 30 days after the apply day, never below zero. Figures are worked by hand.
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.models.cost import CostSnapshot
from app.models.team import Team
from app.schemas.recommendation import (
    Recommendation,
    RecommendationEvidence,
    RecommendationSeverity,
    RecommendationType,
)
from app.services.realized_savings import realized_savings
from app.services.recommendation_actions import apply_recommendation

APPLIED_ON = date(2026, 3, 15)


@pytest.fixture
def team(db_session):
    t = Team(name="Savings Team")
    db_session.add(t)
    db_session.commit()
    return t


def _rec(gpu_type="a100", provider="aws", estimated=5000.0):
    return Recommendation(
        type=RecommendationType.IDLE_GPU,
        title=f"Idle {gpu_type.upper()} GPUs on {provider.upper()}",
        description="Idle capacity",
        severity=RecommendationSeverity.HIGH,
        estimated_savings_usd=estimated,
        evidence=RecommendationEvidence(
            provider=provider,
            gpu_type=gpu_type,
            date_range={"start_date": "2026-03-01", "end_date": "2026-03-14"},
        ),
    )


def _cost(db_session, team, start, days, daily, gpu_type="a100", provider="aws"):
    for i in range(days):
        db_session.add(
            CostSnapshot(
                team_id=team.id,
                date=start + timedelta(days=i),
                provider=provider,
                gpu_type=gpu_type,
                cost_usd=Decimal(str(daily)),
            )
        )
    db_session.commit()


def _before(db_session, team, daily=1000, **kw):
    _cost(db_session, team, APPLIED_ON - timedelta(days=14), 14, daily, **kw)


def _after(db_session, team, days, daily, **kw):
    _cost(db_session, team, APPLIED_ON + timedelta(days=1), days, daily, **kw)


def _apply(db_session, team, rec=None, applied_on=APPLIED_ON):
    action, _ = apply_recommendation(db_session, team.id, rec or _rec(), status="applied", applied_on=applied_on)
    return action


def _today(days_after):
    return APPLIED_ON + timedelta(days=days_after + 1)


def test_applying_records_the_baseline(db_session, team):
    _before(db_session, team, daily=1000)

    action = _apply(db_session, team)

    baseline = action.recommendation_snapshot["baseline"]
    assert baseline["daily_cost_usd"] == 1000.0
    assert baseline["days"] == 14
    assert baseline["applied_on"] == "2026-03-15"


def test_a_lower_cost_afterwards_is_a_realized_saving(db_session, team):
    # baseline $1,000/day; 10 days at $600 -> ($1,000 - $600) x 10 = $4,000; first 7 days = $2,800
    _before(db_session, team, daily=1000)
    _apply(db_session, team)
    _after(db_session, team, days=10, daily=600)

    result = realized_savings(db_session, team.id, today=_today(10))

    [item] = result.items
    assert item.status == "realized"
    assert item.days_observed == 10
    assert item.baseline_daily_cost_usd == 1000.0
    assert item.actual_daily_cost_usd == 600.0
    assert item.realized_savings_usd == 4000.00
    assert item.realized_7d_usd == 2800.00
    assert item.realized_30d_usd is None  # not 30 days yet
    assert result.total_realized_usd == 4000.00


def test_no_saving_when_cost_did_not_drop(db_session, team):
    _before(db_session, team, daily=1000)
    _apply(db_session, team)
    _after(db_session, team, days=10, daily=1000)

    [item] = realized_savings(db_session, team.id, today=_today(10)).items

    assert item.realized_savings_usd == 0.0
    assert item.status == "no_saving"


def test_a_cost_rise_is_not_a_negative_saving(db_session, team):
    _before(db_session, team, daily=1000)
    _apply(db_session, team)
    _after(db_session, team, days=10, daily=1300)

    result = realized_savings(db_session, team.id, today=_today(10))

    assert result.items[0].realized_savings_usd == 0.0
    assert result.total_realized_usd == 0.0


def test_the_first_week_is_reported_as_measuring(db_session, team):
    _before(db_session, team, daily=1000)
    _apply(db_session, team)
    _after(db_session, team, days=3, daily=500)

    [item] = realized_savings(db_session, team.id, today=_today(3)).items

    assert item.status == "measuring"
    assert item.realized_savings_usd == 1500.00  # so far: $500 x 3
    assert item.realized_7d_usd is None


def test_the_window_stops_at_30_days(db_session, team):
    _before(db_session, team, daily=1000)
    _apply(db_session, team)
    _after(db_session, team, days=40, daily=900)

    [item] = realized_savings(db_session, team.id, today=_today(40)).items

    assert item.days_observed == 30
    assert item.realized_savings_usd == 3000.00  # $100 x 30
    assert item.realized_30d_usd == 3000.00


def test_days_not_yet_finished_are_not_counted(db_session, team):
    # Data for "today" is partial, so it is left out
    _before(db_session, team, daily=1000)
    _apply(db_session, team)
    _after(db_session, team, days=5, daily=600)

    [item] = realized_savings(db_session, team.id, today=APPLIED_ON + timedelta(days=5)).items

    assert item.days_observed == 4


def test_only_the_affected_gpu_group_counts(db_session, team):
    _before(db_session, team, daily=1000)
    _before(db_session, team, daily=5000, gpu_type="h100")
    _apply(db_session, team)
    _after(db_session, team, days=10, daily=600)
    _after(db_session, team, days=10, daily=9000, gpu_type="h100")  # unrelated group got pricier

    [item] = realized_savings(db_session, team.id, today=_today(10)).items

    assert item.realized_savings_usd == 4000.00


def test_reapplying_keeps_the_original_baseline(db_session, team):
    _before(db_session, team, daily=1000)
    _apply(db_session, team)
    _after(db_session, team, days=10, daily=600)

    action = _apply(db_session, team, applied_on=APPLIED_ON + timedelta(days=10))  # clicked again later

    assert action.recommendation_snapshot["baseline"]["applied_on"] == "2026-03-15"
    assert action.recommendation_snapshot["baseline"]["daily_cost_usd"] == 1000.0


def test_without_cost_history_there_is_no_baseline(db_session, team):
    _apply(db_session, team)
    _after(db_session, team, days=10, daily=600)

    [item] = realized_savings(db_session, team.id, today=_today(10)).items

    assert item.status == "no_baseline"
    assert item.realized_savings_usd == 0.0


def test_dismissed_recommendations_are_not_counted(db_session, team):
    _before(db_session, team, daily=1000)
    apply_recommendation(db_session, team.id, _rec(), status="dismissed", applied_on=APPLIED_ON)
    _after(db_session, team, days=10, daily=600)

    result = realized_savings(db_session, team.id, today=_today(10))

    assert result.items == []
    assert result.total_realized_usd == 0.0


def test_another_teams_actions_and_costs_are_separate(db_session, team):
    other = Team(name="Other Team")
    db_session.add(other)
    db_session.commit()
    _before(db_session, team, daily=1000)
    _before(db_session, other, daily=1000)
    _apply(db_session, other)
    _after(db_session, other, days=10, daily=100)
    _after(db_session, team, days=10, daily=1000)

    assert realized_savings(db_session, team.id, today=_today(10)).items == []
    [theirs] = realized_savings(db_session, other.id, today=_today(10)).items
    assert theirs.realized_savings_usd == 9000.00


def test_the_savings_endpoint_reports_only_the_callers_team(db_session, team):
    """Through the real route: apply via the API, then GET /recommendations/savings for each team."""
    from fastapi.testclient import TestClient

    from app.auth.deps import get_current_user_optional
    from app.auth.rbac import require_team_admin_or_api_key
    from app.auth.team_resolution import TeamContext, verify_team_api_key_or_session
    from app.core.db import get_db
    from app.main import app

    other = Team(name="Stranger Team")
    db_session.add(other)
    db_session.commit()
    today = date.today()
    _cost(db_session, team, today - timedelta(days=14), 14, 1000)
    caller = {"team_id": team.id}

    def _get_db():
        yield db_session

    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[require_team_admin_or_api_key] = lambda: TeamContext(team_id=caller["team_id"])
    # GET /savings is open to any member (viewers included), POST /apply needs admin or a key
    app.dependency_overrides[verify_team_api_key_or_session] = lambda: TeamContext(team_id=caller["team_id"])
    app.dependency_overrides[get_current_user_optional] = lambda: None
    try:
        client = TestClient(app)
        applied = client.post("/api/v1/recommendations/apply", json={"recommendation": _rec().model_dump(mode="json")})
        assert applied.status_code == 200, applied.text

        body = client.get("/api/v1/recommendations/savings").json()
        [item] = body["items"]
        assert item["baseline_daily_cost_usd"] == 1000.0
        assert item["status"] == "measuring"  # applied today: nothing observed yet
        assert body["total_realized_usd"] == 0.0
        assert "Baseline" in body["method"]

        caller["team_id"] = other.id
        assert client.get("/api/v1/recommendations/savings").json()["items"] == []
    finally:
        for dep in (get_db, require_team_admin_or_api_key, verify_team_api_key_or_session, get_current_user_optional):
            app.dependency_overrides.pop(dep, None)


def test_dismiss_then_reapply_keeps_the_original_baseline(db_session, team):
    # A re-captured baseline over days 6-19 would mostly be post-saving ($600) and erase the saving
    _before(db_session, team, daily=1000)
    _apply(db_session, team)
    _after(db_session, team, days=20, daily=600)
    apply_recommendation(db_session, team.id, _rec(), status="dismissed", applied_on=APPLIED_ON + timedelta(days=10))
    action = _apply(db_session, team, applied_on=APPLIED_ON + timedelta(days=20))

    assert action.recommendation_snapshot["baseline"]["daily_cost_usd"] == 1000.0
    [item] = realized_savings(db_session, team.id, today=_today(20)).items
    assert item.realized_savings_usd == 8000.00  # $400 x 20


def test_two_recommendations_on_the_same_gpus_are_counted_once(db_session, team):
    _before(db_session, team, daily=1000)
    _apply(db_session, team, rec=_rec(estimated=5000.0))
    long_job = Recommendation(
        type=RecommendationType.LONG_RUNNING_JOB,
        title="Long-running job",
        description="Long job",
        severity=RecommendationSeverity.LOW,
        estimated_savings_usd=250.0,
        evidence=RecommendationEvidence(provider="aws", gpu_type="a100", job_id="job-1"),
    )
    _apply(db_session, team, rec=long_job)
    _after(db_session, team, days=10, daily=600)

    result = realized_savings(db_session, team.id, today=_today(10))

    assert len(result.items) == 2
    assert all(i.realized_savings_usd == 4000.00 for i in result.items)
    assert result.total_realized_usd == 4000.00  # the same $400/day drop, once
    assert sum(i.counted_in_total for i in result.items) == 1


def test_a_group_shut_down_while_other_data_arrives_saved_its_whole_baseline(db_session, team):
    # a100 rows stop after applying, but the team's h100 data keeps arriving: a100 cost $0 those days
    _before(db_session, team, daily=1000)
    _apply(db_session, team)
    _after(db_session, team, days=10, daily=300, gpu_type="h100")

    [item] = realized_savings(db_session, team.id, today=_today(10)).items

    assert item.days_observed == 10
    assert item.actual_daily_cost_usd == 0.0
    assert item.realized_savings_usd == 10000.00


def test_an_ingestion_outage_is_not_a_saving(db_session, team):
    # No data at all from the team after applying: nothing observed, nothing claimed
    _before(db_session, team, daily=1000)
    _apply(db_session, team)

    [item] = realized_savings(db_session, team.id, today=_today(10)).items

    assert item.days_observed == 0
    assert item.realized_savings_usd == 0.0
    assert item.status == "measuring"
