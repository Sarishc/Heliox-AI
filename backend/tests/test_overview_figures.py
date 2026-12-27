"""The overview compares only like with like, and says "unknown" where nothing was measured."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi import HTTPException

from app.api.routes.costs import get_cost_kpis, get_daily_costs_by_gpu, get_resource_breakdown, get_top_projects
from app.models.cost import CostSnapshot, UsageSnapshot
from app.models.team import Team
from app.services.daily_digest import DailyDigestGenerator
from app.services.forecasting import ForecastingService
from app.services.scheduling_forecast import SchedulingForecastService

TODAY = date.today()


@pytest.fixture
def team(db_session):
    team = Team(name="Overview Team")
    db_session.add(team)
    db_session.commit()
    return team


def spend(db, team, days_ago, cost="100.00", gpu="a100"):
    day = TODAY - timedelta(days=days_ago)
    db.add(CostSnapshot(team_id=team.id, date=day, provider="aws", gpu_type=gpu, cost_usd=Decimal(cost)))
    db.commit()


def last_ten_days(db, team):
    return get_resource_breakdown(
        db=db, start_date=TODAY - timedelta(days=9), end_date=TODAY, api_key=SimpleNamespace(team_id=team.id)
    )


def test_a_period_is_not_compared_with_one_the_data_covers_in_part(db_session, team):
    for days_ago in range(12):  # two days reach into the ten before
        spend(db_session, team, days_ago)

    part = last_ten_days(db_session, team)
    assert part["summary"]["change_percent"] is None
    assert part["resources"][0]["change_percent"] is None

    for days_ago in range(12, 20):
        spend(db_session, team, days_ago, "50.00")
    whole = last_ten_days(db_session, team)
    assert whole["summary"]["change_percent"] == pytest.approx((1000 - 600) / 600 * 100, abs=0.1)


def test_the_month_is_not_compared_with_one_the_data_covers_in_part(db_session, team):
    spend(db_session, team, 0)
    kpi = get_cost_kpis(db=db_session, api_key=SimpleNamespace(team_id=team.id))[0]
    assert (kpi["change"], kpi["changeLabel"]) == (None, "since the 1st")


def test_waste_is_unknown_not_zero_without_the_agent(db_session, team):
    spend(db_session, team, 1)
    summary = last_ten_days(db_session, team)["summary"]
    assert summary["idle_waste_usd"] is None and summary["utilization_percent"] is None


def test_daily_spend_puts_every_spelling_of_a_gpu_together_and_keeps_teams_apart(db_session, team):
    other = Team(name="Someone Else")
    db_session.add(other)
    db_session.commit()
    spend(db_session, team, 1, "10.00", "a100")
    spend(db_session, team, 1, "5.00", "Nvidia Tesla A100 GPU")
    spend(db_session, other, 1, "999.00")

    key = SimpleNamespace(team_id=team.id)
    rows = get_daily_costs_by_gpu(db=db_session, start_date=TODAY - timedelta(days=3), end_date=TODAY, api_key=key)
    assert [(r.date, r.gpu_type, r.cost_usd) for r in rows] == [(TODAY - timedelta(days=1), "a100", 15.0)]


@pytest.mark.parametrize("route", [get_daily_costs_by_gpu, get_top_projects])
def test_reversed_dates_are_refused(db_session, team, route):
    with pytest.raises(HTTPException) as refused:
        route(
            db=db_session,
            start_date=TODAY,
            end_date=TODAY - timedelta(days=1),
            api_key=SimpleNamespace(team_id=team.id),
        )
    assert refused.value.status_code == 400


def test_the_digest_covers_seven_and_thirty_days(db_session, team):
    for days_ago in range(1, 41):
        spend(db_session, team, days_ago, "1.00")
    digest = DailyDigestGenerator(db_session).generate_daily_digest(TODAY - timedelta(days=1))
    assert (digest.total_weekly_cost, digest.total_monthly_cost) == (7.0, 30.0)


def test_demand_ignores_the_day_still_being_measured(db_session, team):
    today = datetime.now(timezone.utc).date()
    for days_ago in range(20):
        hours = Decimal("240.0") if days_ago else Decimal("10.0")
        db_session.add(
            UsageSnapshot(
                team_id=team.id, date=today - timedelta(days=days_ago), provider="aws", gpu_type="a100", gpu_hours=hours
            )
        )
    db_session.commit()
    result = SchedulingForecastService(db_session).forecast(team_id=team.id, horizon_days=3)
    assert result["projections"][0]["date"] == str(today)
    assert [p["required_gpus"] for p in result["projections"]] == [10.0] * 3


def test_one_odd_day_does_not_move_the_forecast_but_a_new_level_does(db_session):
    service = ForecastingService(db_session, redis_client=None)
    steady = np.full(30, 100.0)
    spiked, risen = steady.copy(), steady.copy()
    spiked[-4] = 400.0
    risen[-7:] = 200.0

    values, lower, upper = (np.asarray(x) for x in service._moving_average_forecast(spiked, 7)[:3])
    assert values == pytest.approx(np.full(7, 100.0), abs=1)
    assert upper[0] - lower[0] > 50  # it happened once, so it may happen again
    assert np.asarray(service._moving_average_forecast(risen, 7)[0])[0] >= 195
