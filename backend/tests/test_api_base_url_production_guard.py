"""HLX-002: production must not start with a localhost or non-HTTPS API_BASE_URL.

API_BASE_URL builds the SAML ACS URL and SP entity ID that identity providers
post assertions to. Its default is http://localhost:8000, so a production deploy
that forgets to set it would advertise an ACS on the customer's own machine and
break SAML sign-in.
"""

import pytest
from cryptography.fernet import Fernet

from app.core.config import Settings

_FERNET_KEY = Fernet.generate_key().decode()

_PRODUCTION_BASE = dict(
    ENV="production",
    SECRET_KEY="production-secret-key-at-least-32-characters-long-x",
    DATABASE_URL="postgresql://heliox:strong-password@db.internal:5432/heliox",
    REDIS_URL="rediss://cache.internal:6380/0",
    CORS_ORIGINS=["https://app.heliox.example"],
    INTEGRATIONS_ENCRYPTION_KEY=_FERNET_KEY,
    FRONTEND_URL="https://app.heliox.example",
)


def _production(api_base_url: str) -> Settings:
    return Settings(_env_file=None, **_PRODUCTION_BASE, API_BASE_URL=api_base_url)


def test_production_accepts_https_public_api_base_url():
    assert _production("https://api.heliox.example").API_BASE_URL == "https://api.heliox.example"


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8000",  # the default
        "https://localhost:8000",
        "https://127.0.0.1",
        "https://[::1]:8000",
        "https://api.localhost",
        "http://api.heliox.example",  # not HTTPS
        "api.heliox.example",  # no scheme
        "",
        " https://api.heliox.example",
    ],
)
def test_production_rejects_local_or_non_https_api_base_url(url):
    with pytest.raises(ValueError, match="API_BASE_URL"):
        _production(url)


def test_production_rejects_the_unset_default(monkeypatch):
    monkeypatch.delenv("API_BASE_URL", raising=False)
    with pytest.raises(ValueError, match="API_BASE_URL"):
        Settings(_env_file=None, **_PRODUCTION_BASE)


@pytest.mark.parametrize("env", ["dev", "staging"])
def test_non_production_keeps_localhost_default(env, monkeypatch):
    monkeypatch.delenv("API_BASE_URL", raising=False)
    settings = Settings(
        _env_file=None,
        ENV=env,
        SECRET_KEY="test-secret-key-at-least-32-characters-long-for-pytest",
        REDIS_URL="redis://localhost:6379/0",
        INTEGRATIONS_ENCRYPTION_KEY=_FERNET_KEY,
    )
    assert settings.API_BASE_URL == "http://localhost:8000"
