"""HLX-090: a monthly value report for the economic buyer, delivered by email without a login.

Figures are worked by hand. Seeded March 2026: an A100 group on AWS cost $1,000 a day for the 14 days
before the recommendation was applied on 15 March (baseline $1,000), then $600 a day for the 16 days
from 16 to 31 March. Realized = (1000 - 600) x 16 = $6,400. March spend = 14 x 1000 + 16 x 600 =
$23,600; February had 5 days at $100 = $500.
"""

import asyncio
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.core.config import get_settings
from app.models.alert_settings import AlertSettings
from app.models.cost import CostSnapshot
from app.models.team import Team
from app.schemas.recommendation import (
    Recommendation,
    RecommendationEvidence,
    RecommendationSeverity,
    RecommendationType,
)
from app.services import realized_savings as realized_module
from app.services.monthly_value_report import (
    get_monthly_value_report,
    previous_month,
    send_monthly_value_report,
)
from app.services.recommendation_actions import apply_recommendation
from app.tasks import slack_tasks

MARCH = date(2026, 3, 1)
APPLIED_ON = date(2026, 3, 15)


def _cost(db, team, start, days, daily, gpu_type="a100", provider="aws"):
    for i in range(days):
        db.add(
            CostSnapshot(
                team_id=team.id,
                date=start + timedelta(days=i),
                provider=provider,
                gpu_type=gpu_type,
                cost_usd=Decimal(str(daily)),
            )
        )
    db.commit()


def _seed(db, name="Value Team", email="cfo@acme-ml.dev"):
    team = Team(name=name)
    db.add(team)
    db.flush()
    db.add(AlertSettings(team_id=team.id, enable_slack=False, enable_email=True, email_recipients=email))
    db.commit()
    _cost(db, team, date(2026, 2, 20), 5, 100)
    _cost(db, team, date(2026, 3, 1), 14, 1000)
    rec = Recommendation(
        type=RecommendationType.IDLE_GPU,
        title="Idle A100 GPUs on AWS",
        description="Idle capacity",
        severity=RecommendationSeverity.HIGH,
        estimated_savings_usd=5000.0,
        evidence=RecommendationEvidence(provider="aws", gpu_type="a100", date_range={}),
    )
    apply_recommendation(db, team.id, rec, status="applied", applied_on=APPLIED_ON)
    _cost(db, team, date(2026, 3, 16), 16, 600)
    return team


@pytest.fixture
def outbox(tmp_path, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "RESEND_API_KEY", "")
    monkeypatch.setattr(settings, "EMAIL_DEV_OUTBOX_DIR", str(tmp_path / "outbox"))
    monkeypatch.setattr(settings, "FRONTEND_URL", "http://localhost:3000")
    return tmp_path / "outbox"


@pytest.fixture
def after_march(monkeypatch):
    """The API reads "today" from here; the report is run on 1 April."""
    monkeypatch.setattr(realized_module, "utc_today", lambda: date(2026, 4, 1))


def test_previous_month_is_the_whole_calendar_month_before():
    assert previous_month(date(2026, 4, 1)) == (date(2026, 3, 1), date(2026, 3, 31))
    assert previous_month(date(2026, 1, 1)) == (date(2025, 12, 1), date(2025, 12, 31))
    assert previous_month(date(2026, 3, 1)) == (date(2026, 2, 1), date(2026, 2, 28))


def test_report_figures_are_worked_by_hand(db_session, after_march):
    team = _seed(db_session)

    report = get_monthly_value_report(db_session, team.id, MARCH)

    assert (report.start_date, report.end_date) == (date(2026, 3, 1), date(2026, 3, 31))
    assert report.spend_usd == 23600.0
    assert report.previous_spend_usd == 500.0
    assert report.realized_savings_usd == 6400.0
    [item] = report.realized_items
    assert item["title"] == "Idle A100 GPUs on AWS"
    assert item["realized_savings_usd"] == 6400.0


@pytest.fixture
def api_for(db_session):
    """GET /recommendations/savings as a member of the given team, through the real route."""
    from fastapi.testclient import TestClient

    from app.auth.team_resolution import TeamContext, verify_team_api_key_or_session
    from app.core.db import get_db
    from app.main import app

    def _get_db():
        yield db_session

    def make(team_id):
        app.dependency_overrides[get_db] = _get_db
        app.dependency_overrides[verify_team_api_key_or_session] = lambda: TeamContext(team_id=team_id)
        return TestClient(app)

    try:
        yield make
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(verify_team_api_key_or_session, None)


def test_report_realized_total_equals_the_api(db_session, api_for, after_march):
    team = _seed(db_session)
    client = api_for(team.id)

    api = client.get("/api/v1/recommendations/savings").json()
    report = get_monthly_value_report(db_session, team.id, MARCH)

    assert report.realized_savings_usd == api["total_realized_usd"] == 6400.0
    assert [i["realized_savings_usd"] for i in report.realized_items] == [
        i["realized_savings_usd"] for i in api["items"] if i["counted_in_total"]
    ]


def test_report_lands_in_the_outbox_with_the_same_numbers(db_session, outbox, after_march):
    team = _seed(db_session)

    assert asyncio.run(send_monthly_value_report(db_session, team.id, MARCH)) is True

    [path] = list(outbox.glob("*.json"))
    message = json.loads(path.read_text())
    assert message["to"] == ["cfo@acme-ml.dev"]
    assert "March 2026" in message["subject"]
    assert "$6,400.00" in message["subject"]
    for text in ("$6,400.00", "$23,600.00", "Idle A100 GPUs on AWS", "Value Team"):
        assert text in message["html"]


def test_other_teams_numbers_never_appear(db_session, outbox, after_march):
    mine = _seed(db_session)
    other = _seed(db_session, name="Stranger Team", email="x@other.dev")
    _cost(db_session, other, date(2026, 3, 20), 1, 99999, gpu_type="h100")

    report = get_monthly_value_report(db_session, mine.id, MARCH)

    assert report.spend_usd == 23600.0
    assert report.realized_savings_usd == 6400.0


def test_team_without_email_gets_nothing(db_session, outbox, after_march):
    team = _seed(db_session)
    db_session.query(AlertSettings).filter_by(team_id=team.id).update({"enable_email": False})
    db_session.commit()

    assert asyncio.run(send_monthly_value_report(db_session, team.id, MARCH)) is False
    assert not outbox.exists() or not list(outbox.glob("*.json"))


def test_a_month_without_spend_sends_nothing(db_session, outbox, after_march):
    team = _seed(db_session)
    assert asyncio.run(send_monthly_value_report(db_session, team.id, date(2026, 6, 1))) is False


class _Session:
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self.db

    def __exit__(self, *exc):
        return False


def test_task_reports_the_previous_month_once(db_session, outbox, monkeypatch):
    team = _seed(db_session)
    monkeypatch.setattr(realized_module, "utc_today", lambda: date(2026, 4, 1))
    monkeypatch.setattr(slack_tasks, "_utcnow", lambda: datetime(2026, 4, 1, 9, 0, tzinfo=timezone.utc))
    seen = []
    monkeypatch.setattr(slack_tasks, "_already_sent", lambda key: key in seen)
    ttls = []
    monkeypatch.setattr(slack_tasks, "_mark_sent", lambda key, ttl=0: (seen.append(key), ttls.append(ttl)))
    monkeypatch.setattr(slack_tasks, "_team_ids_with_alerts_enabled", lambda db: [team.id])
    monkeypatch.setattr(slack_tasks, "SessionLocal", lambda: _Session(db_session))

    assert slack_tasks.send_monthly_value_report_task.run()["sent"] is True
    assert slack_tasks.send_monthly_value_report_task.run()["sent"] is False  # same month: skipped
    assert len(list(outbox.glob("*.json"))) == 1
    assert seen and "2026-03" in seen[0]
    assert ttls == [slack_tasks.MONTHLY_SENT_TTL_SECONDS] and ttls[0] > 31 * 24 * 3600


def test_beat_runs_it_on_the_first_of_the_month():
    from app.celery_app import celery_app

    entry = celery_app.conf.beat_schedule["monthly-value-report"]
    assert entry["task"] == "app.tasks.slack_tasks.send_monthly_value_report_task"
    assert entry["schedule"].day_of_month == {1}


def test_a_failed_delivery_raises_so_the_task_retries(db_session, monkeypatch, after_march):
    from app.services import email_notifications

    team = _seed(db_session)

    async def failing(**kwargs):
        return False

    monkeypatch.setattr(email_notifications, "send_email_alert", failing)
    monkeypatch.setattr(email_notifications, "is_email_enabled", lambda: True)
    with pytest.raises(RuntimeError, match="could not be delivered"):
        asyncio.run(send_monthly_value_report(db_session, team.id, MARCH))


def test_team_and_title_are_escaped_in_the_email(db_session, outbox, after_march):
    team = _seed(db_session, name="<script>alert(1)</script>")

    asyncio.run(send_monthly_value_report(db_session, team.id, MARCH))

    [path] = list(outbox.glob("*.json"))
    html_body = json.loads(path.read_text())["html"]
    assert "<script>" not in html_body and "&lt;script&gt;" in html_body
