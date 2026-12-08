"""HLX-001: production must not start with a localhost or non-HTTPS FRONTEND_URL.

FRONTEND_URL builds password-reset, email-verification and invite links and the
post-SSO redirect. Its default is http://localhost:3000, so a production deploy
that forgets to set it would mail users links to their own machine.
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
    API_BASE_URL="https://api.heliox.example",
)


def _production(frontend_url: str) -> Settings:
    return Settings(_env_file=None, **_PRODUCTION_BASE, FRONTEND_URL=frontend_url)


def test_production_accepts_https_public_frontend_url():
    assert _production("https://app.heliox.example").FRONTEND_URL == "https://app.heliox.example"


def test_production_accepts_trailing_slash_and_path():
    assert _production("https://heliox.example/app/").FRONTEND_URL == "https://heliox.example/app/"


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:3000",  # the default
        "https://localhost:3000",
        "https://LOCALHOST",
        "https://localhost.",
        "https://127.0.0.1:3000",
        "https://127.1.2.3",
        "https://0.0.0.0",
        "https://[::1]:3000",
        "https://app.localhost",
        "https://evil@localhost",
        "https://LOCALHOST..",
        "https://localhost.localdomain",
        "https://ip6-localhost",
        "https://[::]",
        "https://[::ffff:127.0.0.1]",
    ],
)
def test_production_rejects_local_frontend_url(url):
    with pytest.raises(ValueError, match="FRONTEND_URL"):
        _production(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://app.heliox.example",  # not HTTPS
        "app.heliox.example",  # no scheme
        "https://",  # no host
        "",
        "javascript:alert(1)",
        " https://app.heliox.example",  # whitespace would end up in every emailed link
        "https://app.heliox.example\n",
    ],
)
def test_production_rejects_non_https_or_malformed_frontend_url(url):
    with pytest.raises(ValueError, match="FRONTEND_URL"):
        _production(url)


def test_production_rejects_the_unset_default(monkeypatch):
    """Leaving FRONTEND_URL unset falls back to the localhost default, which must fail."""
    monkeypatch.delenv("FRONTEND_URL", raising=False)
    with pytest.raises(ValueError, match="FRONTEND_URL"):
        Settings(_env_file=None, **_PRODUCTION_BASE)


@pytest.mark.parametrize("env", ["dev", "staging"])
def test_non_production_keeps_localhost_default(env, monkeypatch):
    monkeypatch.delenv("FRONTEND_URL", raising=False)
    settings = Settings(
        _env_file=None,
        ENV=env,
        SECRET_KEY="test-secret-key-at-least-32-characters-long-for-pytest",
        REDIS_URL="redis://localhost:6379/0",
        INTEGRATIONS_ENCRYPTION_KEY=_FERNET_KEY,
    )
    assert settings.FRONTEND_URL == "http://localhost:3000"
