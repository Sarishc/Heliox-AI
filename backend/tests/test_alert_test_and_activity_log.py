"""HLX-092 "Send test alert" and HLX-098: the activity log shows who changed what, to owners and admins only."""

import json
import re
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.api.routes import alerts_webhook
from app.api.routes.alert_settings import _to_response
from app.core import audit
from app.core.config import get_settings
from app.models.alert_settings import AlertSettings
from app.models.audit_log import AuditLog
from app.models.team_api_key import TeamAPIKey
from app.schemas.alert_settings import AlertSettingsCreate, AlertSettingsResponse, AlertSettingsUpdate
from app.services.webhook_secrets import set_webhook_url
from test_alert_delivery_sink import _emails, outbox, slack_sink  # noqa: F401 (fixtures)
from test_team_members import client, team  # noqa: F401 (fixtures)


@pytest.fixture(autouse=True)
def not_limited(monkeypatch):
    monkeypatch.setattr(alerts_webhook, "is_rate_limited", lambda *a: (False, 60))


def _test_alert(client: TestClient, team_id: str, person: dict):
    return client.post("/api/v1/alerts/test", json={"team_id": team_id}, headers=person["auth"])


def test_a_test_alert_reaches_slack_and_email_once(db_session, client, team, slack_sink, outbox):  # noqa: F811
    team_id, people = team
    url, received = slack_sink
    set_webhook_url(db_session, UUID(team_id), url)
    settings = db_session.query(AlertSettings).one()
    settings.enable_email, settings.email_recipients = True, "a@example.com, b@example.com"
    db_session.commit()

    response = _test_alert(client, team_id, people["admin"])
    assert (response.status_code, response.json()) == (200, {"slack": "sent", "email": "sent"})
    assert len(received) == 1 and "Test alert" in received[0]["text"]
    [email] = _emails(outbox)
    assert email["to"] == ["admin@example.com"]  # never the recipients: anyone's address can be typed there
    assert db_session.query(AuditLog).filter(AuditLog.action == "alert_test_sent").count() == 1


def test_a_test_alert_says_which_channel_failed(db_session, client, team, monkeypatch):  # noqa: F811
    """Email is turned on for the team, but the server can't send email."""
    team_id, people = team
    db_session.add(AlertSettings(team_id=UUID(team_id), enable_email=True, email_recipients="a@example.com"))
    db_session.commit()
    monkeypatch.setattr(get_settings(), "RESEND_API_KEY", "")
    monkeypatch.setattr(get_settings(), "EMAIL_DEV_OUTBOX_DIR", "")
    assert _test_alert(client, team_id, people["owner"]).json() == {"slack": "not_set_up", "email": "failed"}


def test_a_test_alert_is_refused(db_session, client, team, monkeypatch):  # noqa: F811
    team_id, people = team
    assert _test_alert(client, team_id, people["owner"]).status_code == 400  # nothing set up
    db_session.add(AlertSettings(team_id=UUID(team_id), enable_email=True, email_recipients="a@example.com"))
    db_session.commit()
    for person in ("viewer", "other"):
        assert _test_alert(client, team_id, people[person]).status_code == 403
    monkeypatch.setattr(alerts_webhook, "is_rate_limited", lambda *a: (True, 12))
    response = _test_alert(client, team_id, people["owner"])
    assert (response.status_code, response.headers["Retry-After"]) == (429, "12")


def _log(client: TestClient, team_id: str, person: dict, query: str = ""):
    return client.get(f"/api/v1/teams/{team_id}/audit-logs{query}", headers=person["auth"])


def test_changes_are_recorded_with_who_made_them(db_session, client, team):  # noqa: F811
    team_id, people = team
    raw = TeamAPIKey.generate_key()
    db_session.add(TeamAPIKey(team_id=UUID(team_id), key_name="CI", key_hash=TeamAPIKey.hash_key(raw), is_active=True))
    db_session.commit()

    admin = people["admin"]["auth"]
    budget = client.post("/api/v1/budgets", json={"environment": "prod", "monthly_budget_usd": 500}, headers=admin)
    assert budget.status_code == 201, budget.text
    path = f"/api/v1/budgets/{budget.json()['id']}"
    changed = client.put(path, json={"monthly_budget_usd": 700}, headers={"X-API-Key": raw})
    assert changed.status_code == 200 and float(changed.json()["monthly_budget_usd"]) == 700
    assert client.delete(path, headers=admin).status_code == 204
    email = {"team_id": team_id, "enable_email": True, "email_recipients": "a@example.com"}
    assert client.post("/api/v1/alerts/email", json=email, headers=admin).status_code == 201
    assert client.delete(f"/api/v1/alerts/email?team_id={team_id}", headers=admin).status_code == 204
    # the raw Slack address is a secret, so it is not in the log
    hook = "https://hooks.slack.com/services/T000/B000/SECRETPART"
    saved = client.post("/api/v1/alerts/webhook", json={"team_id": team_id, "slack_webhook_url": hook}, headers=admin)
    assert saved.status_code == 201, saved.text
    assert client.delete(f"/api/v1/alerts/webhook?team_id={team_id}", headers=admin).status_code == 204
    new_total = {"monthly_budget_usd": 900}
    assert client.put(f"/api/v1/teams/{team_id}/budget", json=new_total, headers=admin).status_code == 200

    response = _log(client, team_id, people["owner"])
    assert response.status_code == 200
    log = {entry["action"]: entry for entry in response.json()}
    assert log["budget_changed"]["actor_name"] == "API key CI"
    assert log["budget_changed"]["metadata"]["monthly_budget_usd"].startswith("700")
    for action in (
        "budget_created",
        "budget_disabled",
        "email_alerts_set",
        "email_alerts_disabled",
        "slack_alerts_set",
        "slack_alerts_removed",
        "team_budget_changed",
    ):
        assert log[action]["actor_name"] == "admin@example.com", action
    assert "SECRETPART" not in json.dumps(response.json())
    assert "a@example.com" not in json.dumps(response.json())
    assert log["email_alerts_set"]["metadata"] == {"recipients": 1}


def test_an_entry_that_cannot_be_written_does_not_undo_the_answer(db_session, client, team, monkeypatch):  # noqa: F811
    """The budget is saved; an error here would make people create it twice."""

    def broken(*args, **kwargs):
        raise OperationalError("INSERT", {}, Exception("down"))

    monkeypatch.setattr(audit, "record_audit_event", broken)
    team_id, people = team
    body = {"environment": "prod", "monthly_budget_usd": 500}
    created = client.post("/api/v1/budgets", json=body, headers=people["admin"]["auth"])
    assert created.status_code == 201, created.text
    assert _log(client, team_id, people["owner"]).json() == []


def test_one_odd_entry_does_not_hide_the_log(db_session, client, team):  # noqa: F811
    team_id, people = team
    db_session.add(AuditLog(team_id=UUID(team_id), actor_type="user", actor_id="ops@x", action="a", event_metadata={}))
    db_session.commit()
    [entry] = _log(client, team_id, people["owner"]).json()
    assert entry["actor_name"] is None


def test_alert_recipients_are_limited(client, team):  # noqa: F811
    team_id, people = team
    many = ",".join(f"p{n}@example.com" for n in range(21))
    body = {"team_id": team_id, "enable_email": True, "email_recipients": many}
    assert client.post("/api/v1/alerts/email", json=body, headers=people["admin"]["auth"]).status_code == 422


def test_email_alerts_can_be_turned_off_without_recipients(client, team):  # noqa: F811
    team_id, people = team
    body = {"team_id": team_id, "enable_email": False}  # no email_recipients at all
    response = client.post("/api/v1/alerts/email", json=body, headers=people["admin"]["auth"])
    assert response.status_code == 201, response.text
    assert (response.json()["enabled"], response.json()["recipient_count"]) == (False, 0)


def test_the_general_alert_settings_have_the_same_limit():
    many = ",".join(f"p{n}@example.com" for n in range(21))
    for schema, given in ((AlertSettingsCreate, {"team_id": uuid4()}), (AlertSettingsUpdate, {})):
        with pytest.raises(ValueError, match="At most 20"):
            schema(email_recipients=many, **given)
        assert schema(email_recipients="a@x.com," * 50, **given).email_recipients == "a@x.com"


def test_recipients_saved_before_the_limit_can_still_be_read(db_session, team):  # noqa: F811
    many = ",".join(f"p{n}@example.com" for n in range(25))
    settings = AlertSettings(team_id=UUID(team[0]), email_recipients=many)
    db_session.add(settings)
    db_session.commit()
    assert AlertSettingsResponse(**_to_response(settings, db_session)).email_recipients == many


def test_test_alerts_are_limited_per_person(db_session, client, team, monkeypatch):  # noqa: F811
    """Another team of the same person gives no extra messages."""
    keys = []
    monkeypatch.setattr(alerts_webhook, "is_rate_limited", lambda key, *a: (keys.append(key), (True, 1))[1])
    team_id, people = team
    db_session.add(AlertSettings(team_id=UUID(team_id), enable_email=True, email_recipients="a@example.com"))
    db_session.commit()
    assert _test_alert(client, team_id, people["owner"]).status_code == 429
    assert team_id not in keys[0]


def test_the_log_is_for_owners_and_admins_of_that_team_and_comes_in_pages(db_session, client, team):  # noqa: F811
    team_id, people = team
    for n in range(5):
        db_session.add(
            AuditLog(team_id=UUID(team_id), actor_type="system", actor_id=None, action=f"a{n}", event_metadata={})
        )
    db_session.commit()
    assert _log(client, team_id, people["viewer"]).status_code == 403
    assert _log(client, team_id, people["other"]).status_code == 403
    other_team = people["other"]["auth"]["X-Team-Id"]
    assert _log(client, other_team, people["other"]).json() == []
    pages = [_log(client, team_id, people["owner"], f"?limit=2&offset={o}").json() for o in (0, 2, 4)]
    assert [len(page) for page in pages] == [2, 2, 1]
    assert len({entry["id"] for page in pages for entry in page}) == 5
    assert _log(client, team_id, people["owner"], "?limit=100000").status_code == 422


def test_every_recorded_action_has_words_in_the_app():
    root = Path(__file__).resolve().parents[2]
    source = "\n".join(
        p.read_text() for folder in ("api", "services") for p in (root / "backend/app" / folder).rglob("*.py")
    )
    actions = set(re.findall(r'(?<!\w)action="([a-z_]+)"', source))
    actions |= set(re.findall(r'record_change\(\s*db,\s*auth_ctx,\s*"([a-z_]+)"', source))
    actions |= set(re.findall(r'_record\(db, current_user, [\w.]+, "([a-z_]+)"', source))
    actions |= set(re.findall(r'ALERT_ACTION = "([a-z_]+)"', source))
    assert len(actions) > 25
    words = (root / "apps/app/lib/activity.ts").read_text()
    assert [a for a in sorted(actions) if f"  {a}: " not in words] == []
