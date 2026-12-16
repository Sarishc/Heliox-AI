"""HLX-031: with EMAIL_DEV_OUTBOX_DIR set and no Resend key, verification and password reset
work end to end locally. Each email lands in the folder as .json + .html instead of being sent."""

import json
import re
import uuid
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.db import get_db
from app.main import app
from app.models.user import User

# Unique per run: login rate limits live in Redis, which the SQLite and PostgreSQL passes share
EMAIL = f"outbox-user-{uuid.uuid4().hex[:8]}@example.com"
PASSWORD = "first-password-123"


@pytest.fixture
def client(db_session: Session):
    def _get_db():
        yield db_session

    app.dependency_overrides[get_db] = _get_db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.fixture
def outbox(tmp_path, monkeypatch) -> Path:
    settings = get_settings()
    monkeypatch.setattr(settings, "RESEND_API_KEY", "")
    monkeypatch.setattr(settings, "EMAIL_DEV_OUTBOX_DIR", str(tmp_path / "outbox"))
    monkeypatch.setattr(settings, "FRONTEND_URL", "http://localhost:3000")
    return tmp_path / "outbox"


def _messages(outbox: Path) -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted(outbox.glob("*.json"))]


def _token_from_link(message: dict, page: str) -> str:
    match = re.search(rf'href="http://localhost:3000/{page}\?token=([^"]+)"', message["html"])
    assert match, f"no {page} link in: {message['html'][:300]}"
    return match.group(1)


def test_verification_email_lands_in_the_outbox_and_its_link_verifies(client, db_session, outbox):
    registered = client.post("/api/v1/auth/register", json={"email": EMAIL, "password": PASSWORD})
    assert registered.status_code == 201, registered.text
    assert registered.json()["email_configured"] is True
    assert registered.json()["email_delivery"] == "dev_outbox"

    (message,) = _messages(outbox)
    assert message["to"] == [EMAIL]
    assert "Verify" in message["subject"]
    assert list(outbox.glob("*.html")), "an .html copy to open in a browser"
    assert outbox.stat().st_mode & 0o777 == 0o700
    assert {p.stat().st_mode & 0o777 for p in outbox.iterdir()} == {0o600}, "files hold live links"

    verified = client.get("/api/v1/auth/verify-email", params={"token": _token_from_link(message, "verify-email")})
    assert verified.status_code == 200, verified.text
    db_session.expire_all()
    assert db_session.query(User).filter_by(email=EMAIL).one().email_verified is True


def test_password_reset_email_lands_in_the_outbox_and_its_link_resets(client, outbox):
    assert client.post("/api/v1/auth/register", json={"email": EMAIL, "password": PASSWORD}).status_code == 201
    asked = client.post("/api/v1/auth/forgot-password", json={"email": EMAIL})
    assert asked.status_code == 202, asked.text

    reset_mail = [m for m in _messages(outbox) if "Reset" in m["subject"]]
    assert len(reset_mail) == 1
    token = _token_from_link(reset_mail[0], "reset-password")
    new_password = "second-password-456"
    reset = client.post("/api/v1/auth/reset-password", json={"token": token, "new_password": new_password})
    assert reset.status_code == 200, reset.text

    assert client.post("/api/v1/auth/login", data={"username": EMAIL, "password": new_password}).status_code == 200
    assert client.post("/api/v1/auth/login", data={"username": EMAIL, "password": PASSWORD}).status_code == 401


def test_without_resend_or_an_outbox_reset_still_says_email_is_not_configured(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "RESEND_API_KEY", "")
    monkeypatch.setattr(settings, "EMAIL_DEV_OUTBOX_DIR", "")
    assert client.post("/api/v1/auth/forgot-password", json={"email": EMAIL}).status_code == 503


@pytest.mark.parametrize("env", ["production", "staging", "Production", "STAGING"])
def test_the_outbox_is_refused_outside_development(env):
    with pytest.raises(ValueError, match="EMAIL_DEV_OUTBOX_DIR"):
        Settings(
            ENV=env,
            EMAIL_DEV_OUTBOX_DIR="/tmp/outbox",
            SECRET_KEY="x" * 64,
            INTEGRATIONS_ENCRYPTION_KEY=Fernet.generate_key().decode(),
            CORS_ORIGINS=["https://app.example.com"],
            # HLX-001: production also refuses a localhost FRONTEND_URL
            FRONTEND_URL="https://app.example.com",
            API_BASE_URL="https://api.example.com",  # HLX-002: production refuses a localhost API_BASE_URL
            # Production refuses a localhost Redis first; give it a real-looking one so the outbox check is what fails
            REDIS_URL="redis://redis.internal:6379/0",
        )


def test_the_outbox_is_never_written_in_production_even_if_settings_were_patched(outbox, monkeypatch):
    import asyncio

    from app.services.email_notifications import is_email_configured, send_email_alert

    monkeypatch.setattr(get_settings(), "ENV", "production")
    assert is_email_configured() is False
    assert asyncio.run(send_email_alert(to_emails=[EMAIL], subject="s", html_body="b")) is False
    assert not outbox.exists()


@pytest.mark.parametrize("env", ["dev", "DEV"])
def test_development_envs_may_use_the_outbox(env):
    settings = Settings(ENV=env, EMAIL_DEV_OUTBOX_DIR="/tmp/outbox", SECRET_KEY="x" * 64)
    assert settings.EMAIL_DEV_OUTBOX_DIR == "/tmp/outbox"


def test_a_resend_key_takes_precedence_over_the_outbox(outbox, monkeypatch):
    import asyncio
    import sys
    import types

    from app.services.email_notifications import email_delivery_mode, send_email_alert

    sent = []
    fake_resend = types.SimpleNamespace(
        api_key=None,
        Emails=types.SimpleNamespace(send=lambda params: sent.append(params) or types.SimpleNamespace(id="x")),
    )
    monkeypatch.setitem(sys.modules, "resend", fake_resend)
    monkeypatch.setattr(get_settings(), "RESEND_API_KEY", "re_test_dummy")
    assert email_delivery_mode() == "resend"
    assert asyncio.run(send_email_alert(to_emails=[EMAIL], subject="s", html_body="b")) is True
    assert len(sent) == 1
    assert not outbox.exists()
