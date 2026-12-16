"""Production HTTPS redirect: browsers are redirected, the web app's private calls are not."""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.middleware import security_headers


def _get(monkeypatch, peer, headers=None, env="production", path="/api/v1/auth/me"):
    monkeypatch.setattr(security_headers, "get_settings", lambda: SimpleNamespace(ENV=env))
    app = FastAPI()
    app.add_middleware(security_headers.SecurityHeadersMiddleware)

    @app.get("/{rest:path}")
    def anything(rest: str):
        return {"ok": True}

    client = TestClient(app, base_url="http://api.internal", client=(peer, 40000), follow_redirects=False)
    return client.get(path, headers=headers or {})


@pytest.mark.parametrize("env", ["production", "staging"])
@pytest.mark.parametrize("peer", ["127.0.0.1", "10.1.2.3", "fd12:3456::7", "::ffff:10.1.2.3"])
def test_the_web_apps_private_call_is_answered(monkeypatch, peer, env):
    response = _get(monkeypatch, peer, env=env)
    assert response.status_code == 200
    assert "strict-transport-security" in response.headers


@pytest.mark.parametrize(
    "peer, headers",
    [
        ("203.0.113.9", {}),  # a browser on the internet, straight to the API
        ("2001:db8::9", {}),
        ("not-an-ip", {}),
        ("203.0.113.9", {"X-Forwarded-Proto": "http"}),
        ("10.1.2.3", {"X-Forwarded-Proto": "http"}),  # a load balancer reporting a plain-HTTP browser
    ],
)
def test_plain_http_from_outside_is_redirected(monkeypatch, peer, headers):
    response = _get(monkeypatch, peer, headers)
    assert response.status_code == 301
    assert response.headers["location"] == "https://api.internal/api/v1/auth/me"


def test_https_at_the_load_balancer_is_answered(monkeypatch):
    assert _get(monkeypatch, "10.1.2.3", {"X-Forwarded-Proto": "https"}).status_code == 200


def test_private_headers_do_not_turn_a_public_peer_into_a_private_one(monkeypatch):
    assert _get(monkeypatch, "203.0.113.9", {"X-Forwarded-For": "10.1.2.3"}).status_code == 301
