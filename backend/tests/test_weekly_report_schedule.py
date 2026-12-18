"""HLX-094: each team chooses the day and hour (UTC) its weekly report is sent, and gets it once a week."""

import json
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from celery.exceptions import Retry

from app.api.routes.alerts_webhook import _next_send
from app.core.config import get_settings
from app.models.alert_settings import AlertSettings
from app.models.team import Team
from app.tasks import slack_tasks

WEDNESDAY_14 = datetime(2026, 12, 16, 14, 0, tzinfo=timezone.utc)


LONG_AGO = datetime(2026, 12, 1, tzinfo=timezone.utc)


def _team(db, name, *, weekday=0, hour=9, enabled=True, email="ops@acme-ml.dev", last=LONG_AGO):
    team = Team(name=name)
    db.add(team)
    db.flush()
    db.add(
        AlertSettings(
            team_id=team.id,
            enable_slack=False,
            enable_email=bool(email),
            email_recipients=email,
            weekly_report_enabled=enabled,
            weekly_report_weekday=weekday,
            weekly_report_hour=hour,
            last_weekly_report_at=last,
        )
    )
    db.commit()
    return team


def test_only_teams_whose_hour_has_come_are_picked(db_session):
    due = _team(db_session, "Due", weekday=2, hour=14)
    _team(db_session, "Later today", weekday=2, hour=15)
    _team(db_session, "Tomorrow", weekday=3, hour=14)
    _team(db_session, "Switched off", weekday=2, hour=14, enabled=False)
    _team(db_session, "No channel", weekday=2, hour=14, email=None)
    _team(db_session, "Already sent", weekday=2, hour=14, last=datetime(2026, 12, 16, 14, 0, 5, tzinfo=timezone.utc))

    assert slack_tasks._teams_for_weekly_report(db_session, WEDNESDAY_14) == [due.id]


def test_a_missed_hour_is_caught_up_for_twelve_hours(db_session):
    team = _team(db_session, "Missed", weekday=2, hour=14)
    pick = slack_tasks._teams_for_weekly_report
    assert pick(db_session, datetime(2026, 12, 16, 13, 0, tzinfo=timezone.utc)) == []
    assert pick(db_session, datetime(2026, 12, 16, 17, 0, tzinfo=timezone.utc)) == [team.id]  # worker was down at 14
    assert pick(db_session, datetime(2026, 12, 17, 1, 0, tzinfo=timezone.utc)) == [team.id]
    assert pick(db_session, datetime(2026, 12, 17, 2, 0, tzinfo=timezone.utc)) == []  # too late: next week


def test_a_sent_report_is_not_sent_again_the_next_hour(db_session, monkeypatch):
    import asyncio

    team = _team(db_session, "Once", weekday=2, hour=14)
    sent = []

    async def send(db, team_id):
        sent.append(team_id)
        return True

    monkeypatch.setattr(slack_tasks, "send_weekly_report_report", send)
    monkeypatch.setattr(slack_tasks, "_utcnow", lambda: WEDNESDAY_14)
    assert asyncio.run(slack_tasks._send_weekly_report(db_session, team.id)) is True
    assert sent == [team.id]
    later = datetime(2026, 12, 16, 15, tzinfo=timezone.utc)
    assert slack_tasks._teams_for_weekly_report(db_session, later) == []


def test_a_sunday_evening_slot_is_caught_up_after_midnight(db_session):
    team = _team(db_session, "Sunday", weekday=6, hour=22)
    pick = slack_tasks._teams_for_weekly_report
    assert pick(db_session, datetime(2026, 12, 20, 22, 0, tzinfo=timezone.utc)) == [team.id]  # Sunday 22:00
    assert pick(db_session, datetime(2026, 12, 21, 3, 0, tzinfo=timezone.utc)) == [team.id]  # Monday 03:00
    assert pick(db_session, datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)) == []  # past the 12 hours


def test_a_report_that_did_not_go_out_is_tried_again_next_hour(db_session, monkeypatch):
    import asyncio

    team = _team(db_session, "Slack down", weekday=2, hour=14)

    async def send(db, team_id):
        return False  # e.g. the only channel refused it

    monkeypatch.setattr(slack_tasks, "send_weekly_report_report", send)
    monkeypatch.setattr(slack_tasks, "_utcnow", lambda: WEDNESDAY_14)
    assert asyncio.run(slack_tasks._send_weekly_report(db_session, team.id)) is False
    db_session.expire_all()
    last = db_session.query(AlertSettings.last_weekly_report_at).filter_by(team_id=team.id).scalar()
    assert slack_tasks._aware(last) == LONG_AGO  # not stamped
    later = datetime(2026, 12, 16, 15, tzinfo=timezone.utc)
    assert slack_tasks._teams_for_weekly_report(db_session, later) == [team.id]


def test_the_admin_trigger_picks_every_team_with_the_report_on(db_session):
    a = _team(db_session, "A", weekday=0, hour=9)
    b = _team(db_session, "B", weekday=5, hour=22)
    _team(db_session, "Off", enabled=False)
    assert set(slack_tasks._teams_for_weekly_report(db_session, None)) == {a.id, b.id}


def test_a_new_team_waits_for_its_next_slot(db_session):
    team = Team(name="New")
    db_session.add(team)
    db_session.flush()
    db_session.add(AlertSettings(team_id=team.id, enable_email=True, email_recipients="ops@acme-ml.dev"))
    db_session.commit()
    row = db_session.query(AlertSettings).filter_by(team_id=team.id).one()
    assert row.last_weekly_report_at is not None  # counts as sent when created: no report for a slot already past


def test_existing_teams_keep_monday_at_nine(db_session):
    team = Team(name="Defaults")
    db_session.add(team)
    db_session.flush()
    db_session.add(AlertSettings(team_id=team.id, enable_email=True, email_recipients="ops@acme-ml.dev"))
    db_session.commit()
    row = db_session.query(AlertSettings).filter_by(team_id=team.id).one()
    assert (row.weekly_report_enabled, row.weekly_report_weekday, row.weekly_report_hour) == (True, 0, 9)


@pytest.mark.parametrize(
    "weekday,hour,expected",
    [
        (2, 15, datetime(2026, 12, 16, 15, tzinfo=timezone.utc)),  # later today
        (2, 14, datetime(2026, 12, 23, 14, tzinfo=timezone.utc)),  # this hour has started: next week
        (2, 13, datetime(2026, 12, 23, 13, tzinfo=timezone.utc)),
        (0, 9, datetime(2026, 12, 21, 9, tzinfo=timezone.utc)),  # next Monday
        (6, 23, datetime(2026, 12, 20, 23, tzinfo=timezone.utc)),
    ],
)
def test_the_next_send_time(weekday, hour, expected):
    assert _next_send(weekday, hour, WEDNESDAY_14) == expected


# --- the task: once per week, retries only the failed teams -------------------------------------


@pytest.fixture
def run(monkeypatch):
    """Run the weekly task body with ``now`` fixed; returns the teams it sent to and its retries."""
    state = {"now": WEDNESDAY_14, "failing": set()}

    def _run(teams, **kwargs):
        reached, retried = [], []

        async def send(db, team_id):
            reached.append(team_id)
            if team_id in state["failing"]:
                raise RuntimeError("temporary outage")
            return True

        def retry(*args, **kw):
            retried.append(kw)
            raise Retry()

        monkeypatch.setattr(slack_tasks, "send_weekly_report_report", send)
        monkeypatch.setattr(slack_tasks, "_utcnow", lambda: state["now"])
        monkeypatch.setattr(slack_tasks, "_teams_for_weekly_report", lambda db, now: list(teams))
        monkeypatch.setattr(slack_tasks.send_weekly_report_task, "retry", retry)
        try:
            slack_tasks.send_weekly_report_task.run(**kwargs)
        except Retry:
            pass
        return reached, retried

    _run.state = state
    return _run


def test_the_hourly_run_and_the_admin_trigger_pick_the_right_teams(run, db_session):
    a, b = _team(db_session, "A"), _team(db_session, "B")
    assert run([a.id, b.id])[0] == [a.id, b.id]
    assert run([a.id, b.id], all_teams=True)[0] == [a.id, b.id]  # sent again on request (HLX-121)


def test_only_the_failed_team_is_retried_and_still_gets_its_report(run, db_session):
    a, b = _team(db_session, "A"), _team(db_session, "B")
    run.state["failing"] = {a.id}
    reached, retried = run([a.id, b.id])
    assert reached == [a.id, b.id]
    assert [r["kwargs"]["team_ids"] for r in retried] == [[str(a.id)]]

    run.state["failing"] = set()
    reached, retried = run([], team_ids=[str(a.id)])
    assert reached == [a.id] and not retried


def test_no_team_due_sends_nothing(run):
    assert run([])[0] == []


# --- the endpoints and the real email path ------------------------------------------------------


def _fake_report(db, team_id):
    return SimpleNamespace(
        team_name="Acme Weekly",
        start_date=date(2026, 12, 7),
        end_date=date(2026, 12, 13),
        total_spend_usd=1234.0,
        estimated_potential_savings_usd=200.0,
        savings_percent_of_spend=16.2,
        idle_savings_usd=50.0,
        anomaly_count=1,
        top_recommendations=[],
        provider_breakdown=[],
        dashboard_url="http://localhost:3000/dashboard",
    )


def _weekly_emails(outbox: Path) -> list[dict]:
    if not outbox.exists():
        return []
    messages = [json.loads(p.read_text()) for p in sorted(outbox.glob("*.json"))]
    return [m for m in messages if "Acme Weekly" in json.dumps(m)]


def test_an_owner_sets_the_schedule_and_the_report_lands_in_the_outbox(pg_api, tmp_path, monkeypatch):
    client = pg_api.signed_in("weekly")
    team_id = client.team_id

    got = client.get(f"/api/v1/alerts/weekly-report?team_id={team_id}")
    assert got.status_code == 200, got.text
    got = got.json()
    assert (got["enabled"], got["weekday"], got["hour_utc"], got["channels_ready"]) == (True, 0, 9, False)

    saved = client.put(
        "/api/v1/alerts/weekly-report", json={"team_id": team_id, "enabled": True, "weekday": 4, "hour_utc": 16}
    )
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert (body["weekday"], body["hour_utc"]) == (4, 16)
    assert datetime.fromisoformat(body["next_send_at"]).weekday() == 4
    assert body["channels_ready"] is False  # saving a schedule does not switch on a channel

    for bad in ({"weekday": 7, "hour_utc": 9}, {"weekday": 0, "hour_utc": 24}):
        assert client.put("/api/v1/alerts/weekly-report", json={"team_id": team_id, **bad}).status_code == 422

    other = pg_api.signed_in("stranger")
    assert other.get(f"/api/v1/alerts/weekly-report?team_id={team_id}").status_code in (403, 404)
    assert other.put(
        "/api/v1/alerts/weekly-report", json={"team_id": team_id, "weekday": 0, "hour_utc": 9}
    ).status_code in (403, 404)

    # With email set up, the hourly run on Friday 16:00 UTC sends the report to the dev outbox
    outbox = tmp_path / "outbox"
    from app.services import email_notifications

    # The sender reads the settings object it imported; earlier tests may have replaced get_settings()'s
    for s in {
        id(get_settings()): get_settings(),
        id(email_notifications.settings): email_notifications.settings,
    }.values():
        monkeypatch.setattr(s, "RESEND_API_KEY", "")
        monkeypatch.setattr(s, "EMAIL_DEV_OUTBOX_DIR", str(outbox))
        monkeypatch.setattr(s, "ENV", "dev")
    res = client.post(
        "/api/v1/alerts/email", json={"team_id": team_id, "enable_email": True, "email_recipients": "ops@acme-ml.dev"}
    )
    assert res.status_code == 201, res.text

    from app.services import weekly_report

    monkeypatch.setattr(weekly_report, "get_weekly_report_data", _fake_report)
    monkeypatch.setattr(slack_tasks, "SessionLocal", pg_api.session)

    with pg_api.session() as db:  # as if the settings had been saved a while ago
        db.query(AlertSettings).filter(AlertSettings.team_id == team_id).update({"last_weekly_report_at": LONG_AGO})
        db.commit()

    monkeypatch.setattr(slack_tasks, "_utcnow", lambda: datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc))
    slack_tasks.send_weekly_report_task.run()  # Friday 09:00: not this team's hour yet
    assert _weekly_emails(outbox) == []

    monkeypatch.setattr(slack_tasks, "_utcnow", lambda: datetime(2026, 12, 18, 16, 0, tzinfo=timezone.utc))
    slack_tasks.send_weekly_report_task.run()
    sent = _weekly_emails(outbox)
    assert len(sent) == 1
    assert sent[0]["to"] == ["ops@acme-ml.dev"]

    monkeypatch.setattr(slack_tasks, "_utcnow", lambda: datetime(2026, 12, 18, 17, 0, tzinfo=timezone.utc))
    slack_tasks.send_weekly_report_task.run()  # the next hour does not send it again
    assert len(_weekly_emails(outbox)) == 1


def test_the_migration_keeps_monday_at_nine_and_refuses_bad_values():
    import postgres_scratch
    from postgres_scratch import alembic, scratch_database
    from sqlalchemy import create_engine, text
    from sqlalchemy.exc import IntegrityError
    import uuid

    if not postgres_scratch.SERVER_URL:
        pytest.skip("HELIOX_MIGRATION_TEST_SERVER_URL not set")
    with scratch_database("heliox_weekly") as url:
        alembic(url, "upgrade", "042")
        engine = create_engine(url)
        team = uuid.uuid4()
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO teams (id, name, sso_enabled, created_at, updated_at) VALUES (:t, 'T', false, now(), now())"
                ),
                {"t": team},
            )
            conn.execute(
                text(
                    "INSERT INTO alert_settings (id, team_id, burn_rate_threshold_usd_per_day, enable_slack, enable_email, "
                    "created_at, updated_at) VALUES (gen_random_uuid(), :t, 100, false, false, now(), now())"
                ),
                {"t": team},
            )
        alembic(url, "upgrade", "043")
        with engine.connect() as conn:
            row = conn.execute(
                text("SELECT weekly_report_enabled, weekly_report_weekday, weekly_report_hour FROM alert_settings")
            ).one()
        assert tuple(row) == (True, 0, 9)
        with engine.connect() as conn:  # existing teams count as sent at deploy: nobody gets a surprise report
            assert conn.execute(text("SELECT last_weekly_report_at IS NOT NULL FROM alert_settings")).scalar()
        for column, value in (("weekly_report_weekday", 7), ("weekly_report_hour", 24)):
            with pytest.raises(IntegrityError), engine.begin() as conn:
                conn.execute(text(f"UPDATE alert_settings SET {column} = :v"), {"v": value})
        engine.dispose()
        alembic(url, "downgrade", "042")
