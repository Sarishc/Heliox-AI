"""HLX-120: a deployment that forgets ENV, or runs production without CSRF checks, says so at startup."""

import logging

import pytest
from cryptography.fernet import Fernet

from app.core.config import Settings

_PRODUCTION = dict(
    ENV="production",
    SECRET_KEY="production-secret-key-at-least-32-characters-long-x",
    DATABASE_URL="postgresql://heliox:strong-password@db.internal:5432/heliox",
    REDIS_URL="rediss://cache.internal:6380/0",
    CORS_ORIGINS=["https://app.heliox.example"],
    FRONTEND_URL="https://app.heliox.example",
    API_BASE_URL="https://api.heliox.example",
    INTEGRATIONS_ENCRYPTION_KEY=Fernet.generate_key().decode(),
)


@pytest.fixture
def warnings_for(monkeypatch, caplog):
    for name in ("ENV", "CSRF_PROTECTION_ENABLED"):
        monkeypatch.delenv(name, raising=False)

    def build(without=(), **changes):
        caplog.clear()
        values = {k: v for k, v in {**_PRODUCTION, **changes}.items() if k not in without}
        with caplog.at_level(logging.WARNING, logger="app.core.config"):
            Settings(_env_file=None, **values)
        return caplog.text

    return build


def test_a_missing_env_is_reported(warnings_for, monkeypatch):
    assert "ENV is not set" in warnings_for(without=("ENV",))
    monkeypatch.setenv("ENV", "dev")
    assert warnings_for(without=("ENV",)) == ""


def test_production_without_csrf_checks_is_reported(warnings_for):
    assert "CSRF_PROTECTION_ENABLED is off" in warnings_for()
    assert warnings_for(CSRF_PROTECTION_ENABLED=True) == ""
    assert warnings_for(ENV="dev") == ""
