"""HLX-107: Slack webhook URLs cannot point the server at internal or arbitrary hosts (SSRF).

Checked when the URL is saved (schemas, set_webhook_url) and again right before every send.
"""

from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app.auth.deps import get_current_active_user
from app.core.config import get_settings
from app.core.db import get_db
from app.integrations.encryption import get_encryption
from app.main import app
from app.models.alert_settings import AlertSettings
from app.models.team import Team
from app.models.team_member import TeamMember, TeamRole
from app.models.user import User
from app.services.slack_notifications import SlackNotificationService
from app.services.webhook_secrets import get_webhook_url, set_webhook_url
from app.services.webhook_url_policy import WebhookUrlRejected, check_webhook_url

SLACK = "https://hooks.slack.com/services/T000/B000/abcdef"

REFUSED_EVERYWHERE = [
    "http://hooks.slack.com/services/T/B/x",  # not https
    "https://169.254.169.254/latest/meta-data/",  # cloud metadata
    "http://169.254.169.254/latest/meta-data/",
    "https://10.0.0.5/hook",  # private network
    "https://192.168.1.10/hook",
    "https://[fd00::1]/hook",
    "https://hooks.slack.com.evil.example/services/x",  # look-alike host
    "https://evil.example/hooks.slack.com/services/x",
    "https://hooks.slack.com@evil.example/services/x",  # userinfo trick: real host is evil.example
    "https://user:pw@hooks.slack.com/services/x",  # credentials in URL
    "https://hooks.slack.com:8443/services/x",  # non-default port
    "ftp://hooks.slack.com/services/x",
    "hooks.slack.com/services/x",  # no scheme
    "not a url",
    "",
    "   ",
    "https://hooks.slack.com:99999/x",  # invalid port
]


@pytest.fixture
def env(monkeypatch):
    settings = get_settings()

    def set_env(value: str):
        monkeypatch.setattr(settings, "ENV", value)

    return set_env


@pytest.fixture
def loopback(monkeypatch):
    monkeypatch.setattr(get_settings(), "SLACK_WEBHOOK_ALLOW_LOOPBACK", True)


@pytest.mark.parametrize("url", REFUSED_EVERYWHERE)
@pytest.mark.parametrize("env_name", ["dev", "staging", "production"])
def test_internal_and_foreign_urls_are_refused(url, env_name, env):
    env(env_name)
    with pytest.raises(WebhookUrlRejected):
        check_webhook_url(url)


@pytest.mark.parametrize(
    "url", [SLACK, "HTTPS://Hooks.Slack.com/services/T/B/x", "https://hooks.slack.com:443/services/x"]
)
@pytest.mark.parametrize("env_name", ["dev", "staging", "production"])
def test_slack_urls_are_accepted(url, env_name, env):
    env(env_name)
    assert check_webhook_url(url) == url


@pytest.mark.parametrize("url", ["http://127.0.0.1:8080/hook", "http://localhost:9000/hook", "https://[::1]/hook"])
def test_a_local_sink_is_allowed_only_in_development(url, env, loopback):
    env("dev")
    assert check_webhook_url(url) == url
    for env_name in ("staging", "production"):
        env(env_name)
        with pytest.raises(WebhookUrlRejected):
            check_webhook_url(url)


def test_loopback_needs_the_explicit_opt_in_even_in_development(env, monkeypatch):
    """ENV defaults to dev, so dev alone must not open localhost (the app's own admin API, Redis)."""
    env("dev")
    monkeypatch.setattr(get_settings(), "SLACK_WEBHOOK_ALLOW_LOOPBACK", False)
    for url in ("http://127.0.0.1:6379/", "http://localhost:8000/api/v1/admin/demo/seed"):
        with pytest.raises(WebhookUrlRejected):
            check_webhook_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://hooks.slack.com/services/T/B/x y",
        "https://hooks.\tslack.com/services/x",
        "https://hooks.slack.com/serv\nices/x",  # embedded newline (leading/trailing whitespace is stripped)
        "https://hooks.slack.com../services/x",
    ],
)
def test_whitespace_control_characters_and_double_dots_are_refused(url, env):
    env("production")
    with pytest.raises(WebhookUrlRejected):
        check_webhook_url(url)


def test_an_ip_in_the_allowed_hosts_setting_is_ignored(monkeypatch, env):
    env("production")
    monkeypatch.setattr(get_settings(), "SLACK_WEBHOOK_ALLOWED_HOSTS", "hooks.slack.com,169.254.169.254")
    with pytest.raises(WebhookUrlRejected):
        check_webhook_url("https://169.254.169.254/latest/meta-data/")


def test_private_addresses_stay_refused_in_development(env, loopback):
    env("dev")
    for url in ("http://10.0.0.5/hook", "http://169.254.169.254/latest/meta-data/", "http://hooks.slack.com/x"):
        with pytest.raises(WebhookUrlRejected):
            check_webhook_url(url)


def test_the_operator_can_allow_another_host(monkeypatch, env):
    env("production")
    monkeypatch.setattr(get_settings(), "SLACK_WEBHOOK_ALLOWED_HOSTS", "hooks.slack.com, chat.example.com")
    assert check_webhook_url("https://chat.example.com/hooks/abc")
    with pytest.raises(WebhookUrlRejected):
        check_webhook_url("https://other.example.com/hooks/abc")


# ── where it is enforced ──────────────────────────────────────────────────────


@pytest.fixture
def team(db_session):
    team = Team(name=f"Webhook team {uuid4().hex[:6]}")
    db_session.add(team)
    db_session.commit()
    return team


def test_set_webhook_url_refuses_and_stores_nothing(db_session, team, env):
    env("production")
    with pytest.raises(WebhookUrlRejected):
        set_webhook_url(db_session, team.id, "https://169.254.169.254/latest/meta-data/")
    db_session.rollback()
    assert get_webhook_url(db_session, team.id) is None

    set_webhook_url(db_session, team.id, SLACK)
    db_session.commit()
    assert get_webhook_url(db_session, team.id) == SLACK


@pytest.fixture
def owner_client(db_session, team):
    user = User(email=f"owner-{uuid4().hex[:6]}@example.com", hashed_password="x", is_active=True)
    db_session.add(user)
    db_session.commit()
    db_session.add(TeamMember(team_id=team.id, user_id=user.id, role=TeamRole.OWNER))
    db_session.commit()

    def _get_db():
        yield db_session

    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[get_current_active_user] = lambda: user
    try:
        # https: in production the app redirects plain http (that redirect is what a 301 here would be)
        yield TestClient(app, base_url="https://testserver", follow_redirects=False)
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_active_user, None)


def test_the_webhook_endpoint_refuses_an_internal_url(owner_client, db_session, team, env):
    env("production")
    res = owner_client.post(
        "/api/v1/alerts/webhook",
        json={"team_id": str(team.id), "slack_webhook_url": "http://169.254.169.254/latest/meta-data/iam/"},
    )
    assert res.status_code == 422, res.text
    assert "Webhook URL is not allowed" in res.text  # a clear reason, not a 500
    assert get_webhook_url(db_session, team.id) is None

    ok = owner_client.post("/api/v1/alerts/webhook", json={"team_id": str(team.id), "slack_webhook_url": SLACK})
    assert ok.status_code == 201, ok.text
    assert get_webhook_url(db_session, team.id) == SLACK


@pytest.mark.asyncio
async def test_a_url_stored_before_this_check_is_never_sent_to(db_session, team, env, monkeypatch):
    """Rows saved before HLX-107 (or set by hand) are refused at send time, with no request made."""
    env("production")
    db_session.add(
        AlertSettings(
            team_id=team.id,
            enable_slack=True,
            slack_webhook_encrypted=get_encryption().encrypt_string("http://10.0.0.5/internal-admin"),
        )
    )
    db_session.commit()
    calls = []

    async def fake_post(self, url, **kwargs):
        calls.append(url)
        return httpx.Response(200)

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    service = SlackNotificationService(webhook_url=get_webhook_url(db_session, team.id))
    assert await service._send_slack_message(blocks=[], text="test") is False
    assert calls == []

    service = SlackNotificationService(webhook_url=SLACK)
    assert await service._send_slack_message(blocks=[], text="test") is True
    assert calls == [SLACK]
