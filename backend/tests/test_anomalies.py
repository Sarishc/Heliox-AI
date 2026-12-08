"""Tests for anomaly detection endpoint."""

from datetime import date, timedelta
from decimal import Decimal

from app.models.cost import CostSnapshot
from app.models.team import Team
from app.services.anomaly import AnomalyDetectionService


def test_anomaly_detection_basic(db_session):
    team = Team(name="Anomaly Team")
    db_session.add(team)
    db_session.commit()

    start = date(2026, 1, 1)
    for i in range(10):
        db_session.add(
            CostSnapshot(
                team_id=team.id,
                date=start + timedelta(days=i),
                provider="aws",
                gpu_type="a100",
                cost_usd=Decimal("100.00"),
            )
        )
    db_session.commit()

    service = AnomalyDetectionService(db_session)
    result = service.detect(team_id=team.id)
    assert result.projected_monthly_spend >= 0


def _team_with_daily_cost(db_session, name, costs_by_days_ago, gpu_type="a100"):
    team = Team(name=name)
    db_session.add(team)
    db_session.commit()
    for days_ago, cost in costs_by_days_ago.items():
        db_session.add(
            CostSnapshot(
                team_id=team.id,
                date=date.today() - timedelta(days=days_ago),
                provider="aws",
                gpu_type=gpu_type,
                cost_usd=Decimal(str(cost)),
            )
        )
    db_session.commit()
    return team


def test_a_fourfold_day_on_a_flat_baseline_is_reported(db_session):
    """A perfectly steady resource has zero variance; a 4x day must still be an anomaly."""
    costs = {days_ago: 526.98 for days_ago in range(1, 40)}
    costs[20] = 2107.93
    team = _team_with_daily_cost(db_session, "Flat Baseline Team", costs)

    result = AnomalyDetectionService(db_session).detect(team_id=team.id, lookback_days=30)

    spikes = [a for a in result.anomalies if a["type"] == "spend_spike"]
    assert len(spikes) == 1
    spike = spikes[0]
    assert spike["date"] == str(date.today() - timedelta(days=20))
    assert (spike["provider"], spike["gpu_type"]) == ("aws", "a100")
    assert spike["value"] == 2107.93 and spike["baseline_mean"] == 526.98
    assert spike["excess_usd"] == round(2107.93 - 526.98, 2)
    assert spike["severity"] == "high"


def test_alerting_only_looks_at_the_most_recent_days(db_session):
    """The default window is what alerts use: an old spike must not be re-reported every day."""
    costs = {days_ago: 500 for days_ago in range(1, 40)}
    costs[20] = 2000
    team = _team_with_daily_cost(db_session, "Old Spike Team", costs)

    result = AnomalyDetectionService(db_session).detect(team_id=team.id)

    assert [a for a in result.anomalies if a["type"] == "spend_spike"] == []


def test_ordinary_variation_is_not_an_anomaly(db_session):
    costs = {days_ago: 500 + (15 if days_ago % 2 else -15) for days_ago in range(1, 40)}
    costs[5] = 560  # 12% above usual: more than two standard deviations, but not a spike
    team = _team_with_daily_cost(db_session, "Noisy Team", costs)

    result = AnomalyDetectionService(db_session).detect(team_id=team.id, lookback_days=30)

    assert [a for a in result.anomalies if a["type"] == "spend_spike"] == []


def test_a_spike_is_attributed_to_the_resource_that_caused_it(db_session):
    team = _team_with_daily_cost(db_session, "Two Resource Team", {d: 3000 for d in range(1, 30)}, gpu_type="h100")
    for days_ago in range(1, 30):
        db_session.add(
            CostSnapshot(
                team_id=team.id,
                date=date.today() - timedelta(days=days_ago),
                provider="gcp",
                gpu_type="l4",
                cost_usd=Decimal("900" if days_ago == 3 else "100"),
            )
        )
    db_session.commit()

    result = AnomalyDetectionService(db_session).detect(team_id=team.id, lookback_days=14)

    assert [(a["provider"], a["gpu_type"]) for a in result.anomalies if a["type"] == "spend_spike"] == [("gcp", "l4")]


def test_dashboard_window_counts_today_as_day_one(db_session):
    """lookback_days=N covers the last N days including today, not N+1."""
    costs = {days_ago: 500 for days_ago in range(0, 40)}
    costs[1] = 2000
    team = _team_with_daily_cost(db_session, "Window Team", costs)
    service = AnomalyDetectionService(db_session)

    one_day = [a for a in service.detect(team_id=team.id, lookback_days=1).anomalies if a["type"] == "spend_spike"]
    two_days = [a for a in service.detect(team_id=team.id, lookback_days=2).anomalies if a["type"] == "spend_spike"]

    assert one_day == []
    assert [a["date"] for a in two_days] == [str(date.today() - timedelta(days=1))]


def test_alerts_report_a_spike_while_it_is_the_newest_data(db_session):
    """Cost data often lands a day late: a spike on yesterday, with no row for today yet, alerts."""
    costs = {days_ago: 500 for days_ago in range(2, 40)}
    costs[1] = 2000
    team = _team_with_daily_cost(db_session, "Late Data Team", costs)

    spikes = [
        a for a in AnomalyDetectionService(db_session).detect(team_id=team.id).anomalies if a["type"] == "spend_spike"
    ]

    assert [a["date"] for a in spikes] == [str(date.today() - timedelta(days=1))]


def test_alerts_stop_once_a_newer_day_arrives(db_session):
    """Once today's normal row lands, yesterday's spike is no longer re-sent."""
    costs = {days_ago: 500 for days_ago in range(0, 40)}
    costs[1] = 2000
    team = _team_with_daily_cost(db_session, "Moved On Team", costs)

    assert [
        a for a in AnomalyDetectionService(db_session).detect(team_id=team.id).anomalies if a["type"] == "spend_spike"
    ] == []


def test_alerts_ignore_stale_data(db_session):
    """If the newest data is days old, its spike was already alerted on (or is too old to matter)."""
    costs = {days_ago: 500 for days_ago in range(4, 40)}
    costs[3] = 2000
    team = _team_with_daily_cost(db_session, "Stale Team", costs)

    assert [
        a for a in AnomalyDetectionService(db_session).detect(team_id=team.id).anomalies if a["type"] == "spend_spike"
    ] == []


def test_baseline_uses_calendar_days_not_rows(db_session):
    """A resource back after weeks idle is not judged against stale history from before the gap."""
    costs = {days_ago: 100 for days_ago in range(30, 44)}  # ran cheaply a month ago, then stopped
    costs[0] = 400  # back today at a new, normal size
    team = _team_with_daily_cost(db_session, "Gap Team", costs)

    # The 14 rows before today are a month old (4x would look like a spike); the 14 calendar days
    # before today hold no data, so there is no baseline to judge against.
    result = AnomalyDetectionService(db_session).detect(team_id=team.id, lookback_days=30)
    assert [a for a in result.anomalies if a["type"] == "spend_spike"] == []
