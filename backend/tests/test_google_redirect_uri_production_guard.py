"""HLX-070: production with Google sign-in enabled must not use a localhost or non-HTTPS redirect URI.

GOOGLE_REDIRECT_URI defaults to http://localhost:8000/..., so a production deploy that
sets GOOGLE_CLIENT_ID/SECRET but forgets the redirect URI would send users to Google with
a callback on their own machine. Google sign-in stays optional: with no client ID/secret
the redirect URI is never used and the default is accepted.
"""

import pytest
from cryptography.fernet import Fernet

from app.core.config import Settings

_PRODUCTION_BASE = dict(
    ENV="production",
    SECRET_KEY="production-secret-key-at-least-32-characters-long-x",
    DATABASE_URL="postgresql://heliox:strong-password@db.internal:5432/heliox",
    REDIS_URL="rediss://cache.internal:6380/0",
    CORS_ORIGINS=["https://app.heliox.example"],
    INTEGRATIONS_ENCRYPTION_KEY=Fernet.generate_key().decode(),
    FRONTEND_URL="https://app.heliox.example",
    API_BASE_URL="https://api.heliox.example",
)
_GOOGLE = dict(GOOGLE_CLIENT_ID="cid.apps.googleusercontent.com", GOOGLE_CLIENT_SECRET="secret")
_GOOD = "https://api.heliox.example/api/v1/auth/google/callback"


def _production(**overrides) -> Settings:
    return Settings(_env_file=None, **{**_PRODUCTION_BASE, **overrides})


def test_production_accepts_public_https_redirect_uri():
    assert _production(**_GOOGLE, GOOGLE_REDIRECT_URI=_GOOD).GOOGLE_REDIRECT_URI == _GOOD


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8000/api/v1/auth/google/callback",  # the default
        "https://localhost:8000/api/v1/auth/google/callback",
        "https://127.0.0.1/api/v1/auth/google/callback",
        "http://api.heliox.example/api/v1/auth/google/callback",  # not HTTPS
        "",
    ],
)
def test_production_with_google_enabled_rejects_bad_redirect_uri(url):
    with pytest.raises(ValueError, match="GOOGLE_REDIRECT_URI"):
        _production(**_GOOGLE, GOOGLE_REDIRECT_URI=url)


def test_production_with_google_enabled_rejects_the_unset_default(monkeypatch):
    monkeypatch.delenv("GOOGLE_REDIRECT_URI", raising=False)
    with pytest.raises(ValueError, match="GOOGLE_REDIRECT_URI"):
        _production(**_GOOGLE)


@pytest.mark.parametrize("missing", ["GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"])
def test_production_without_full_google_credentials_keeps_default(missing, monkeypatch):
    # Google sign-in is off (not configured), so the redirect URI is unused.
    monkeypatch.delenv("GOOGLE_REDIRECT_URI", raising=False)
    creds = {k: v for k, v in _GOOGLE.items() if k != missing}
    assert _production(**creds).GOOGLE_REDIRECT_URI.startswith("http://localhost")
