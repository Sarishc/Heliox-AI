"""HLX-121: scheduled reports and alerts reach every team, and one team's failure affects only that team."""

import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest
from celery.exceptions import Retry
from redis.exceptions import ConnectionError as RedisConnectionError

from app.models.alert_settings import AlertSettings
from app.models.team import Team
from app.tasks import slack_tasks

REPORTS = [
    (slack_tasks.send_daily_summary_task, "send_daily_summary_report"),
    (slack_tasks.send_weekly_report_task, "send_weekly_report_report"),
]
ALERTS = [
    (slack_tasks.check_burn_rate_task, "check_and_send_burn_rate_alert"),
    (slack_tasks.check_idle_spend_task, "check_and_send_idle_spend_alert"),
    (slack_tasks.check_anomalies_task, "check_and_send_anomaly_alert"),
]
TASKS = REPORTS + ALERTS


@pytest.fixture
def anomalies(monkeypatch):
    found = [{"type": "spend_spike", "date": "2026-12-14", "provider": "aws", "gpu_type": "a100", "severity": "medium"}]
    result = SimpleNamespace(anomalies=found)
    monkeypatch.setattr(slack_tasks.AnomalyDetectionService, "detect", lambda self, *, team_id: result)
    return found


@pytest.fixture
def run(monkeypatch, anomalies):
    """Run a task's body against three teams; returns the teams it reached and how it retried."""
    teams = [uuid4() for _ in range(3)]

    def _run(task, sender, failing=(), only=None):
        reached, retried = [], []

        async def send(db, team_id, *args):
            reached.append(team_id)
            if team_id in failing:
                raise RuntimeError("temporary outage")
            return True

        def retry(*args, **kwargs):
            retried.append(kwargs)
            raise Retry()

        monkeypatch.setattr(slack_tasks, sender, send)
        monkeypatch.setattr(slack_tasks, "_team_ids_with_alerts_enabled", lambda db: teams)
        monkeypatch.setattr(slack_tasks, "_teams_for_weekly_report", lambda db, now: teams)  # HLX-094
        monkeypatch.setattr(task, "retry", retry)
        try:
            task.run(**({"team_ids": only} if only else {}))
        except Retry:
            pass
        return reached, retried

    _run.teams = teams
    return _run


@pytest.mark.parametrize("task,sender", TASKS)
def test_every_team_is_reached(run, task, sender):
    assert run(task, sender)[0] == run.teams


@pytest.mark.parametrize("task,sender", TASKS)
def test_tasks_still_run_after_a_sync_in_the_same_worker(run, task, sender):
    """Syncs use asyncio.run(), which leaves the process without a current event loop."""

    async def sync():
        pass

    asyncio.run(sync())
    reached, retried = run(task, sender)
    assert reached == run.teams and not retried


@pytest.mark.parametrize("task,sender", TASKS)
def test_only_the_failed_team_is_retried(run, task, sender):
    failed = run.teams[0]
    reached, retried = run(task, sender, failing=(failed,))
    assert reached == run.teams  # the others are not held up
    assert [r["kwargs"]["team_ids"] for r in retried] == [[str(failed)]]

    reached, retried = run(task, sender, only=[str(failed)])
    assert reached == [failed] and not retried


def test_teams_with_slack_or_email_enabled_are_found(db_session):
    teams = [Team(name=f"Team {i}") for i in range(3)]
    db_session.add_all(teams)
    db_session.flush()
    slack, email, off = teams
    db_session.add_all(
        [
            AlertSettings(team_id=slack.id, enable_slack=True, slack_webhook_encrypted="x"),
            AlertSettings(team_id=email.id, enable_slack=False, enable_email=True, email_recipients="a@example.com"),
            AlertSettings(team_id=off.id, enable_slack=True, enable_email=True, email_recipients=""),
        ]
    )
    db_session.commit()
    assert set(slack_tasks._team_ids_with_alerts_enabled(db_session)) == {slack.id, email.id}


@pytest.mark.parametrize("task,sender", ALERTS)
def test_an_alert_is_sent_once_a_day_per_team(run, task, sender, monkeypatch):
    failed = run.teams[0]
    run(task, sender, failing=(failed,))
    assert run(task, sender)[0] == [failed]  # the two already alerted are skipped, the failed one is not
    assert run(task, sender)[0] == []

    monkeypatch.setattr(slack_tasks, "_today", lambda: "2099-01-01")
    assert run(task, sender)[0] == run.teams


@pytest.mark.parametrize("task,sender", ALERTS)
def test_alerts_are_sent_when_redis_is_down(run, task, sender, monkeypatch):
    class Down:
        def __getattr__(self, name):
            def fail(*args, **kwargs):
                raise RedisConnectionError("down")

            return fail

    for client in (None, Down()):
        monkeypatch.setattr(slack_tasks, "get_redis", lambda: client)
        for _ in range(2):
            reached, retried = run(task, sender)
            assert reached == run.teams and not retried  # sent once each, not retried as failures


def test_a_new_or_worse_anomaly_is_alerted_the_same_day(run, anomalies):
    task, sender = slack_tasks.check_anomalies_task, "check_and_send_anomaly_alert"
    assert run(task, sender)[0] == run.teams
    assert run(task, sender)[0] == []
    anomalies[0]["severity"] = "high"
    assert run(task, sender)[0] == run.teams
    anomalies.append({**anomalies[0], "gpu_type": "h100"})
    assert run(task, sender)[0] == run.teams
    assert run(task, sender)[0] == []


@pytest.mark.parametrize("task,sender", REPORTS)
def test_a_report_can_be_sent_again_on_request(run, task, sender):
    assert run(task, sender)[0] == run(task, sender)[0] == run.teams
