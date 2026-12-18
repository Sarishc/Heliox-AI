"""Tests for anomaly detection endpoint."""

import asyncio
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from app.models.cost import CostSnapshot, UsageSnapshot
from app.models.job import Job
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


def _job(db_session, team, job_id, days_ago, hours, model="llama", gpu_type="a100", provider="AWS"):
    start = datetime.combine(date.today() - timedelta(days=days_ago), time(1))
    db_session.add(
        Job(
            team_id=team.id,
            job_id=job_id,
            model_name=model,
            gpu_type=gpu_type,
            provider=provider,
            start_time=start,
            end_time=start + timedelta(hours=hours),
            status="completed",
        )
    )
    db_session.commit()


def _spike(db_session, team, kind="spend_spike"):
    result = AnomalyDetectionService(db_session).detect(team_id=team.id)
    [spike] = [a for a in result.anomalies if a["type"] == kind]
    assert not [key for key in spike if key.startswith("_")]
    return spike


def test_a_planted_spend_spike_names_its_model_job_and_baseline(db_session):
    team = _team_with_daily_cost(db_session, "Driver Team", {1: 400, **{d: 100 for d in range(2, 16)}})
    for d in range(1, 16):
        _job(db_session, team, f"bert-{d}", d, 10, model="bert")  # bigger than usual llama, but steady
        _job(db_session, team, f"llama-{d}", d, 2)
    _job(db_session, team, "llama-sweep", 1, 14)
    _job(db_session, team, "elsewhere", 1, 20, model="other", gpu_type="h100")  # another resource

    spike = _spike(db_session, team)

    assert spike["driver"] == {
        "model_name": "llama",
        "gpu_hours": 16.0,
        "baseline_gpu_hours": 2.0,
        "job_id": "llama-sweep",
        "job_gpu_hours": 14.0,
    }
    for text in ("AWS A100", "4.0x its $100.00 average over the previous 14 days", "model llama", "llama-sweep"):
        assert text in spike["message"]


def test_a_spike_no_job_explains_says_so(db_session):
    costs = {1: 400, **{d: 100 for d in range(2, 16)}}
    silent = _team_with_daily_cost(db_session, "No Jobs Team", costs)
    spike = _spike(db_session, silent)
    assert spike["driver"] is None and "No jobs were recorded" in spike["message"]

    steady = _team_with_daily_cost(db_session, "Steady Jobs Team", costs)
    for d in range(1, 16):
        _job(db_session, steady, f"same-{d}", d, 5)
    spike = _spike(db_session, steady)
    assert spike["driver"] is None and "no longer than usual" in spike["message"]


def test_another_teams_jobs_are_never_named(db_session):
    costs = {1: 400, **{d: 100 for d in range(2, 16)}}
    team = _team_with_daily_cost(db_session, "Mine", costs)
    other = _team_with_daily_cost(db_session, "Theirs", costs)
    _job(db_session, other, "their-secret-job", 1, 20)
    spike = _spike(db_session, team)
    assert spike["driver"] is None and "their-secret-job" not in spike["message"]


def test_a_job_running_past_midnight_counts_on_each_day(db_session):
    team = _team_with_daily_cost(db_session, "Midnight Team", {1: 400, **{d: 100 for d in range(2, 16)}})
    _job(db_session, team, "long-run", 2, 43)  # from 01:00 two days ago to 20:00 yesterday: 23 h, then 20 h
    driver = _spike(db_session, team)["driver"]
    assert driver is not None and (driver["gpu_hours"], driver["job_gpu_hours"]) == (20.0, 20.0)
    assert driver["baseline_gpu_hours"] == round(23 / 14, 2)


def test_a_utilization_spike_names_the_gpu_type_that_rose(db_session):
    team = Team(name="Usage Driver Team")
    db_session.add(team)
    db_session.commit()
    for d in range(1, 16):
        for gpu_type, hours in (("a100", 50), ("h100", 100 if d == 1 else 10)):
            db_session.add(
                UsageSnapshot(
                    team_id=team.id,
                    date=date.today() - timedelta(days=d),
                    provider="aws",
                    gpu_type=gpu_type,
                    gpu_hours=Decimal(hours),
                )
            )
    db_session.commit()
    spike = _spike(db_session, team, "utilization_spike")
    assert spike["driver"] == {"provider": "aws", "gpu_type": "h100", "gpu_hours": 100.0, "baseline_gpu_hours": 10.0}
    assert "AWS H100" in spike["message"]


def test_alerts_escape_names_the_customer_chose(monkeypatch):
    from app.services import email_notifications
    from app.services.slack_notifications import SlackNotificationService

    anomaly = {"type": "spend_spike", "severity": "high", "message": "Its longest job was <!channel> <a href='x'>&"}
    blocks = str(SlackNotificationService._create_anomaly_alert_blocks(None, [anomaly]))
    assert "<!channel>" not in blocks and "&lt;!channel&gt;" in blocks

    sent = {}

    async def capture(**kwargs):
        sent.update(kwargs)
        return True

    monkeypatch.setattr(email_notifications, "send_email_alert", capture)
    asyncio.run(email_notifications.send_anomaly_alert_email(to_emails=["a@example.com"], anomalies=[anomaly]))
    assert "<a href" not in sent["html_body"] and "&lt;a href" in sent["html_body"]


def test_a_short_baseline_is_described_truthfully(db_session):
    team = _team_with_daily_cost(db_session, "New Team", {1: 400, **{d: 100 for d in range(2, 9)}})
    assert "average over the 7 days with data in the previous 14 days." in _spike(db_session, team)["message"]
