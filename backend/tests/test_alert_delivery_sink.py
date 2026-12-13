"""HLX-035: an over-budget event is delivered end to end into local sinks.

Slack: a real HTTP server on localhost receives the webhook POST (the real httpx sender runs).
Email: the dev mail outbox (HLX-031) receives the message (the real email sender runs).
Acceptance: one over-budget event -> exactly one Slack payload and exactly one email.
"""

import json
import threading
from datetime import date, timedelta
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from app.core.config import get_settings
from app.models.alert_settings import AlertSettings
from app.models.budget import BudgetEnvironment, BudgetEvent, BudgetPolicy
from app.models.cost import CostSnapshot
from app.models.job import Job
from app.models.team import Team
from app.services.budget_guardrails import BudgetGuardrailsService
from app.services.webhook_secrets import set_webhook_url

AS_OF = date(2026, 1, 10)
RECIPIENT = "finops@example.com"


@pytest.fixture
def slack_sink(monkeypatch):
    """A local Slack stand-in: records every JSON payload POSTed to it.

    The webhook URL policy (HLX-107) refuses non-Slack hosts; its dev-only loopback opt-in lets
    this local server stand in for Slack.
    """
    settings = get_settings()
    monkeypatch.setattr(settings, "SLACK_WEBHOOK_ALLOW_LOOPBACK", True)
    monkeypatch.setattr(settings, "ENV", "dev")
    received: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802 (http.server API)
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            received.append(json.loads(body))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *args):  # keep test output quiet
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/services/T000/B000/XXXX", received
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def outbox(tmp_path, monkeypatch) -> Path:
    settings = get_settings()
    monkeypatch.setattr(settings, "RESEND_API_KEY", "")
    monkeypatch.setattr(settings, "EMAIL_DEV_OUTBOX_DIR", str(tmp_path / "outbox"))
    return tmp_path / "outbox"


def _emails(outbox: Path) -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted(outbox.glob("*.json"))] if outbox.exists() else []


def _team_with_alerts(db, webhook_url: str, *, budget: str, thresholds=None):
    team = Team(name=f"Alert sink team {budget}")
    db.add(team)
    db.commit()
    policy = BudgetPolicy(
        team_id=team.id,
        environment=BudgetEnvironment.prod,
        project=None,
        monthly_budget_usd=Decimal(budget),
        alert_thresholds=thresholds,
        is_enabled=True,
    )
    db.add(policy)
    db.add(AlertSettings(team_id=team.id, enable_email=True, email_recipients=RECIPIENT))
    db.commit()
    set_webhook_url(db, team.id, webhook_url)
    db.commit()
    return team, policy


def _spend(db, team, daily: str, days: int, *, end: date = AS_OF):
    for i in range(days):
        db.add(
            CostSnapshot(
                team_id=team.id,
                date=end - timedelta(days=i),
                provider="aws",
                gpu_type="a100",
                cost_usd=Decimal(daily),
            )
        )
        db.add(  # the day's spend is attributed to the prod policy through its jobs
            Job(
                job_id=f"job-{team.id}-{end - timedelta(days=i)}",
                team_id=team.id,
                model_name="bert",
                provider="aws",
                gpu_type="a100",
                environment="prod",
                start_time=end - timedelta(days=i),
                status="completed",
            )
        )
    db.commit()


def test_an_over_budget_event_sends_exactly_one_slack_payload_and_one_email(db_session, slack_sink, outbox):
    webhook_url, slack_payloads = slack_sink
    team, policy = _team_with_alerts(db_session, webhook_url, budget="1000.00")  # default thresholds 70/85/100%
    _spend(db_session, team, "140.00", 10)  # $1,400 month to date: 140% of budget, every threshold crossed at once

    service = BudgetGuardrailsService(db_session)
    service.evaluate_policy(policy, as_of=AS_OF, send_alerts=True)

    assert len(slack_payloads) == 1, slack_payloads
    assert "1,400" in json.dumps(slack_payloads[0])
    emails = _emails(outbox)
    assert len(emails) == 1, [e["subject"] for e in emails]
    assert emails[0]["to"] == [RECIPIENT]

    # Every crossed threshold is recorded, so later ticks do not alert again for them
    events = db_session.query(BudgetEvent).filter(BudgetEvent.budget_policy_id == policy.id).all()
    assert sorted(float(e.threshold) for e in events) == [0.7, 0.85, 1.0]
    assert {e.delivered_via for e in events} == {"slack,email"}

    # The next scheduler tick in the same month sends nothing new
    service.evaluate_policy(policy, as_of=AS_OF, send_alerts=True)
    assert len(slack_payloads) == 1
    assert len(_emails(outbox)) == 1


def test_crossing_thresholds_on_different_days_alerts_once_per_crossing(db_session, slack_sink, outbox):
    webhook_url, slack_payloads = slack_sink
    team, policy = _team_with_alerts(db_session, webhook_url, budget="1000.00")
    service = BudgetGuardrailsService(db_session)

    _spend(db_session, team, "75.00", 10, end=AS_OF)  # 75%: crosses 70%
    service.evaluate_policy(policy, as_of=AS_OF, send_alerts=True)
    assert len(slack_payloads) == 1
    assert len(_emails(outbox)) == 1

    _spend(db_session, team, "300.00", 1, end=AS_OF + timedelta(days=1))  # 105%: crosses 85% and 100% together
    service.evaluate_policy(policy, as_of=AS_OF + timedelta(days=1), send_alerts=True)
    assert len(slack_payloads) == 2
    assert len(_emails(outbox)) == 2


def test_nothing_is_sent_under_the_first_threshold(db_session, slack_sink, outbox):
    webhook_url, slack_payloads = slack_sink
    team, policy = _team_with_alerts(db_session, webhook_url, budget="1000.00")
    _spend(db_session, team, "50.00", 10)  # 50%

    BudgetGuardrailsService(db_session).evaluate_policy(policy, as_of=AS_OF, send_alerts=True)

    assert slack_payloads == []
    assert _emails(outbox) == []
    assert db_session.query(BudgetEvent).filter(BudgetEvent.budget_policy_id == policy.id).count() == 0
