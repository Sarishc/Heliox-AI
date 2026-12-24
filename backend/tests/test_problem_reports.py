"""HLX-115: a problem report reaches the support inbox with the request id, and is off until an inbox is set."""

import json

import pytest

from app.api.routes.problems import REPORTS_PER_HOUR
from app.core.config import get_settings
from app.services.email_notifications import settings as email_settings

URL = "/api/v1/problems"


@pytest.fixture
def outbox(tmp_path, monkeypatch):
    for name, value in dict(ENV="dev", RESEND_API_KEY="", EMAIL_DEV_OUTBOX_DIR=str(tmp_path / "mail")).items():
        monkeypatch.setattr(email_settings, name, value)  # not always the object get_settings() returns now
    monkeypatch.setattr(get_settings(), "SUPPORT_EMAIL", "help@heliox.test")

    def reports():
        mails = [json.loads(f.read_text()) for f in sorted((tmp_path / "mail").glob("*.json"))]
        return [mail for mail in mails if mail["to"] == ["help@heliox.test"]]

    return reports


def test_the_report_lands_in_the_outbox_with_the_request_id(pg_api, outbox):
    person = pg_api.signed_in("reporter")
    assert person.get(URL).json() == {"available": True}
    sent = person.post(
        URL,
        json={"message": "It <b>broke</b>", "page": "/roi", "failed_request_id": "req-that-failed"},
        headers={"X-Request-ID": "req-of-the-report"},
    )
    assert (sent.status_code, sent.json()) == (201, {"reference": "req-of-the-report"})

    [mail] = outbox()
    for expected in (person.email, person.team_id, "/roi", "req-of-the-report", "req-that-failed"):
        assert expected in mail["html"]
    assert "It &lt;b&gt;broke&lt;/b&gt;" in mail["html"]  # shown as typed, never as markup


def test_it_is_off_until_there_is_an_inbox_and_email(pg_api, outbox, monkeypatch):
    person = pg_api.signed_in("early")
    for settings, missing in ((get_settings(), "SUPPORT_EMAIL"), (email_settings, "EMAIL_DEV_OUTBOX_DIR")):
        with monkeypatch.context() as without:
            without.setattr(settings, missing, "")
            assert person.get(URL).json() == {"available": False}
            assert person.post(URL, json={"message": "Hello"}).status_code == 503


def test_strangers_empty_messages_and_floods_are_refused(pg_api, outbox):
    assert pg_api.anonymous().post(URL, json={"message": "Hello"}).status_code == 401
    person = pg_api.signed_in("busy")
    assert person.post(URL, json={"message": "  "}).status_code == 422
    answers = [person.post(URL, json={"message": "Hello"}).status_code for _ in range(REPORTS_PER_HOUR + 1)]
    assert answers == [201] * REPORTS_PER_HOUR + [429]
    assert len(outbox()) == REPORTS_PER_HOUR
