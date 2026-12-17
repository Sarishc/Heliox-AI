"""
Passwords and other credentials never reach Sentry (S5B).

Before this fix, an unexpected error on a credential route sent the plaintext
password to Sentry in stack-frame local variables: FastAPI's parsed request
body, Pydantic models such as UserCreate (whose repr includes the password), and
hashing arguments. Sentry's default scrubber only matches top-level variable
names, so none of those were caught.

These tests run the application's real init_sentry() with an in-memory transport,
drive the real routes with unique synthetic secrets, and search the serialized
envelopes, byte for byte, as they would leave the process. Nothing leaves the
machine and no real credential is used.
"""

import secrets
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import sentry_sdk
from fastapi.testclient import TestClient
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram
from sentry_sdk.scrubber import EventScrubber

from app.core import metrics, observability
from app.main import app
from app.schemas.user import UserCreate
from test_google_sso_hardening import (
    client,
    environment,
)  # noqa: F401  (fixtures are used by name)
from test_sentry_oauth_redaction import _assert_absent, _event_for, sentry  # noqa: F401


def _secret(label):
    return f"{label}-{secrets.token_hex(12)}"


def _app_client():
    """A client that returns the 500 instead of raising, as a deployed server would."""
    return TestClient(app, raise_server_exceptions=False)


def _frames(event):
    return [frame for value in event["exception"]["values"] for frame in value["stacktrace"]["frames"]]


@pytest.fixture
def private_request_metrics(monkeypatch):
    """
    The request middleware's Prometheus metrics, recorded in a registry of this test's
    own. The process-wide registry is shared by every test, and a request to
    /api/v1/auth/reset-password would otherwise leave that route name in /metrics for
    later tests (test_metrics checks the word "password" never appears there).
    monkeypatch restores the real metrics afterwards, also when the test fails.
    """
    registry = CollectorRegistry()
    labels = ["method", "path_template"]
    replacements = {
        "REQUEST_COUNT": Counter(
            "heliox_http_requests_total",
            "Total HTTP requests",
            [*labels, "status_class"],
            registry=registry,
        ),
        "REQUEST_LATENCY": Histogram(
            "heliox_http_request_duration_seconds",
            "HTTP request latency in seconds",
            labels,
            registry=registry,
        ),
        "ERROR_COUNT": Counter("heliox_http_errors_total", "Total 5xx errors", labels, registry=registry),
        "IN_FLIGHT_REQUESTS": Gauge(
            "heliox_http_requests_in_flight",
            "Requests being processed",
            ["method"],
            registry=registry,
        ),
    }
    for name, replacement in replacements.items():
        monkeypatch.setattr(metrics, name, replacement)
    return registry


def _hash_backend_down(*args, **kwargs):
    raise RuntimeError("password hash backend unavailable")


def _login_failing_in_password_check(password):
    """
    POST /auth/login whose password check fails unexpectedly. The brute-force guards
    are set to "allowed" (the in-memory Redis has no pipelines) so the request
    really reaches verify_password with the submitted password.
    """
    with (
        patch("app.api.routes.auth.check_login_rate_limit", return_value=(False, 0)),
        patch("app.api.routes.auth.is_locked_out", return_value=(False, 0)),
        patch("app.api.routes.auth.is_captcha_required", return_value=False),
        patch("app.api.routes.auth.record_login_attempt", return_value=(False, False, 0)),
        patch(
            "app.crud.user.user.get_by_email",
            return_value=SimpleNamespace(hashed_password="stored-hash"),
        ),
        patch("app.auth.security.pwd_context.verify", side_effect=_hash_backend_down),
    ):
        return _app_client().post(
            "/api/v1/auth/login",
            data={"username": "probe@example.com", "password": password},
        )


# ── The credential routes, end to end ─────────────────────────────────────────


def test_login_error_sends_no_password(client, db_session, sentry):
    password = _secret("LOGIN-PW")
    resp = _login_failing_in_password_check(password)
    assert resp.status_code == 500
    sentry_sdk.flush()

    assert _event_for(sentry, "password hash backend unavailable"), "the failure must still be reported"
    _assert_absent(sentry.payload(), password)


def test_registration_error_sends_no_password(client, db_session, sentry):
    password = _secret("REGISTER-PW")
    body = {
        "email": "probe-register@example.com",
        "password": password,
        "full_name": "Probe",
    }
    with patch("app.crud.user.get_password_hash", side_effect=_hash_backend_down):
        resp = _app_client().post("/api/v1/auth/register", json=body)
    assert resp.status_code == 500
    sentry_sdk.flush()

    assert sentry.items("event")
    # Nested request dicts, the raw body bytes and UserCreate's repr all held it before
    _assert_absent(sentry.payload(), password)


def test_password_reset_error_sends_no_password_or_token(client, db_session, sentry, private_request_metrics):
    new_password, token = _secret("RESET-PW"), _secret("RESET-TOKEN")
    holder = SimpleNamespace(id="user-1", password_reset_token_expires_at=None)

    def _valid_token(db, *, raw_token):
        holder.password_reset_token_expires_at = datetime.now(timezone.utc) + timedelta(minutes=30)
        return holder

    def _store_fails(db, *, user, new_password):  # the new password is a local of this frame
        raise RuntimeError("could not store the new password")

    with (
        patch(
            "app.api.routes.auth.crud_user.get_by_password_reset_token",
            side_effect=_valid_token,
        ),
        patch("app.api.routes.auth.crud_user.reset_password", side_effect=_store_fails),
    ):
        resp = _app_client().post(
            "/api/v1/auth/reset-password",
            json={"token": token, "new_password": new_password},
        )
    assert resp.status_code == 500
    sentry_sdk.flush()

    assert sentry.items("event")
    _assert_absent(sentry.payload(), new_password, token)
    # The request went through the real middleware, into this test's registry only
    recorded = private_request_metrics.get_sample_value(
        "heliox_http_requests_total",
        {
            "method": "POST",
            "path_template": "/api/v1/auth/reset-password",
            "status_class": "5xx",
        },
    )
    assert recorded == 1.0


# ── Credentials in nested data, models and frames ─────────────────────────────


def test_nested_credentials_in_event_data_are_scrubbed(sentry):
    """Extra and breadcrumb data: credential keys are filtered at every depth."""
    values = {name: _secret(name.upper()) for name in ("password", "api_key", "token", "secret", "authorization")}
    sentry_sdk.add_breadcrumb(
        category="auth",
        message="login attempt",
        data={"form": {"password": values["password"]}},
    )
    sentry_sdk.capture_event(
        {
            "message": "synthetic event",
            "level": "error",
            "extra": {
                "payload": {
                    "credentials": {"password": values["password"]},
                    "keys": [{"api_key": values["api_key"]}],
                },
                "headers": {"nested": {"authorization": values["authorization"]}},
                "deep": [[{"secret": values["secret"]}], {"token": values["token"]}],
            },
        }
    )
    sentry_sdk.flush()

    assert _event_for(sentry, "synthetic event")
    _assert_absent(sentry.payload(), *values.values())


def test_a_model_holding_a_password_in_a_failing_frame_is_not_sent(sentry):
    """A Pydantic model's repr includes the password; no key-based scrubber can catch that."""
    password = _secret("MODEL-PW")

    def _create_account(user_in: UserCreate, extras: dict, history: list):
        raise RuntimeError("database unavailable")

    try:
        _create_account(
            UserCreate(email="probe-model@example.com", password=password, full_name="Probe"),
            {"login": {"pw": password}},
            [password, {"again": password}],
        )
    except RuntimeError:
        sentry_sdk.capture_exception()
    sentry_sdk.flush()

    event = _event_for(sentry, "database unavailable")
    _assert_absent(sentry.payload(), password)
    assert not any("vars" in frame for frame in _frames(event)), "frames carry no local variables"


# ── What stays useful for debugging ───────────────────────────────────────────


def test_login_error_keeps_the_debugging_metadata(client, db_session, sentry):
    _login_failing_in_password_check(_secret("PW"))
    sentry_sdk.flush()

    event, transaction = (
        _event_for(sentry, "password hash backend unavailable"),
        sentry.items("transaction")[0],
    )
    error = event["exception"]["values"][-1]
    assert error["type"] == "RuntimeError" and error["value"] == "password hash backend unavailable"
    frames = _frames(event)
    verify = [f for f in frames if f.get("function") == "verify_password"]
    assert verify, "the failing application frame is reported"
    assert verify[0]["filename"].endswith("app/auth/security.py") and isinstance(verify[0]["lineno"], int)
    assert any(f.get("function") == "login" and f.get("module") == "app.api.routes.auth" for f in frames)
    assert event["request"]["url"].endswith("/api/v1/auth/login") and event["request"]["method"] == "POST"
    assert transaction["contexts"]["response"]["status_code"] == 500
    assert event["contexts"]["trace"]["trace_id"] == transaction["contexts"]["trace"]["trace_id"]


# ── Both clients are configured the same way ──────────────────────────────────


def test_api_and_celery_clients_share_the_credential_protections(monkeypatch):
    calls = []
    monkeypatch.setattr(observability.settings, "SENTRY_DSN", "https://public@o0.ingest.sentry.io/0")
    monkeypatch.setattr(sentry_sdk, "init", lambda **kwargs: calls.append(kwargs))
    observability.init_sentry()
    observability.init_sentry_celery()
    assert len(calls) == 2
    for kwargs in calls:
        assert kwargs["include_local_variables"] is False
        assert isinstance(kwargs["event_scrubber"], EventScrubber) and kwargs["event_scrubber"].recursive is True
        assert kwargs["send_default_pii"] is False
        assert kwargs["max_request_body_size"] == "never"
        assert kwargs["before_send"] is observability._sentry_before_send
        assert kwargs["before_breadcrumb"] is observability._sentry_before_breadcrumb
        for hook in ("before_send_transaction", "before_send_span", "before_send_log"):
            assert kwargs[hook] is observability._sentry_redact_oauth_callback


def test_the_running_client_has_the_protections(sentry):
    """What the real initializer produced, not only what it passed."""
    options = sentry_sdk.get_client().options
    assert options["include_local_variables"] is False
    assert options["event_scrubber"].recursive is True
    assert options["send_default_pii"] is False
    assert options["before_send"] is observability._sentry_before_send
