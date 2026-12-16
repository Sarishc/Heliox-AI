"""
OAuth callback credentials (code, state, provider error details) never reach
Sentry: not in error events, transactions, spans or breadcrumbs.

The end-to-end tests run the real init_sentry() configuration with an in-memory
transport and drive Google callbacks through the app, then search the serialized
envelopes, byte for byte, as they would leave the process. Google is faked and
Redis is the in-memory fake, so nothing leaves the machine.
"""

import json
import secrets
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import sentry_sdk
from sentry_sdk.transport import Transport

from app.core import observability
from app.core.observability import (
    _sentry_before_breadcrumb,
    _sentry_before_send,
    _sentry_redact_oauth_callback,
)
from test_google_oauth_state import _browser, _start_in
from test_google_sso_hardening import (  # noqa: F401  (fixtures are used by name)
    _bound_member,
    _team,
    client,
    environment,
)

CALLBACK = "/api/v1/auth/google/callback"


class _CaptureTransport(Transport):
    def __init__(self, options=None):
        super().__init__(options)
        self.envelopes = []

    def capture_envelope(self, envelope):
        self.envelopes.append(envelope)

    def payload(self) -> bytes:
        return b"".join(envelope.serialize() for envelope in self.envelopes)

    def items(self, kind):
        return [
            json.loads(item.payload.get_bytes())
            for envelope in self.envelopes
            for item in envelope.items
            if item.type == kind
        ]


@pytest.fixture
def sentry(monkeypatch):
    """The application's own Sentry configuration, every trace sampled, sent to memory."""
    transport = _CaptureTransport()
    real_init = sentry_sdk.init

    def _init(*args, **kwargs):
        kwargs.update(transport=transport, traces_sample_rate=1.0)
        kwargs.pop("profiles_sample_rate", None)
        return real_init(*args, **kwargs)

    monkeypatch.setattr(observability.settings, "SENTRY_DSN", "https://public@o0.ingest.sentry.io/0")
    monkeypatch.setattr(sentry_sdk, "init", _init)
    observability.init_sentry()
    assert sentry_sdk.get_client().is_active(), "init_sentry() did not start Sentry"
    try:
        yield transport
    finally:
        sentry_sdk.flush()
        sentry_sdk.get_client().close()
        real_init()  # back to a disabled client for the rest of the run


def _secret(label):
    return f"{label}-{secrets.token_hex(12)}"


def _google_callback(browser, query):
    """A callback with Google faked: the token exchange fails, so the error path logs and reports."""
    with (
        patch("app.api.routes.auth_oauth.exchange_code_for_token", new_callable=AsyncMock) as exchange,
        patch("app.api.routes.auth_oauth.get_google_userinfo", new_callable=AsyncMock),
    ):
        exchange.side_effect = RuntimeError("token exchange failed")
        return browser.get(f"{CALLBACK}?{query}")


def _event_for(sentry, text):
    """
    The event this test caused, by its message or error text. Not simply the first one: when Python
    happens to collect an earlier test's SQLite connection, SQLAlchemy logs an error and Sentry
    reports that too.
    """
    events = sentry.items("event")
    for event in events:
        errors = event.get("exception", {}).get("values", [])
        if event.get("message") == text or (errors and errors[-1]["value"] == text):
            return event
    raise AssertionError(f"no event for {text!r} among {len(events)} reported")


def _assert_absent(payload: bytes, *values):
    for value in values:
        assert value.encode() not in payload, f"LEAK: {value!r} reached a Sentry envelope"


# ── End to end: serialized outgoing payloads ────────────────────────────────


def test_failed_callback_reports_no_code_or_state(client, db_session, sentry):
    team = _team(db_session)
    browser = _browser()
    state = _start_in(browser, team)
    code = _secret("CODE")

    resp = _google_callback(browser, f"code={code}&state={state}")
    assert resp.status_code == 302 and "error=oauth_failed" in resp.headers["location"]
    sentry_sdk.flush()

    event, transactions = _event_for(sentry, "token exchange failed"), sentry.items("transaction")
    assert transactions, "the callback should still be traced"
    _assert_absent(sentry.payload(), code, state)

    # What stays useful: the path, the error, the status and trace correlation
    transaction = transactions[0]
    assert CALLBACK in event["request"]["url"]
    assert event["request"].get("query_string") in (None, "", "[Filtered]")
    assert event["logentry"]["message"] == "Google OAuth callback failed"
    assert event["exception"]["values"][-1]["type"] == "RuntimeError"
    assert transaction["transaction"] == CALLBACK
    assert transaction["contexts"]["response"]["status_code"] == 302
    assert event["contexts"]["trace"]["trace_id"] == transaction["contexts"]["trace"]["trace_id"]


def test_successful_callback_transaction_reports_no_code_or_state(client, db_session, sentry):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    browser = _browser()
    state = _start_in(browser, team)
    code = _secret("CODE")
    userinfo = {"id": identity.provider_user_id, "email": user.email, "verified_email": True, "name": "G"}
    with (
        patch("app.api.routes.auth_oauth.exchange_code_for_token", new_callable=AsyncMock) as exchange,
        patch("app.api.routes.auth_oauth.get_google_userinfo", new_callable=AsyncMock) as get_userinfo,
    ):
        exchange.return_value = {"access_token": "at", "expires_in": 3600}
        get_userinfo.return_value = userinfo
        resp = browser.get(f"{CALLBACK}?code={code}&state={state}")
    assert resp.status_code == 302 and "error=" not in resp.headers["location"]
    sentry_sdk.flush()

    assert sentry.items("transaction"), "the callback should still be traced"
    _assert_absent(sentry.payload(), code, state)


def test_provider_error_details_are_not_reported(client, db_session, sentry):
    """Google's own error redirect (user cancelled): state and error_description stay out."""
    team = _team(db_session)
    browser = _browser()
    state = _start_in(browser, team)
    description = _secret("DESCRIPTION")

    browser.get(f"{CALLBACK}?error=access_denied&error_description={description}&state={state}")
    _google_callback(browser, f"code=x&state={_secret('FORGED')}&error_description={description}")
    sentry_sdk.flush()

    assert sentry.items("transaction")
    _assert_absent(sentry.payload(), state, description)


def test_google_client_secret_and_code_stay_out_of_stack_frames(client, db_session, sentry):
    """The token exchange fails inside httpx: its frames hold the code and client secret."""
    team = _team(db_session)
    browser = _browser()
    state = _start_in(browser, team)
    code = _secret("CODE")
    secret = observability.settings.GOOGLE_CLIENT_SECRET
    assert len(secret) >= 8

    with patch("httpx.AsyncClient.post", new_callable=AsyncMock, side_effect=httpx.ConnectError("unreachable")):
        resp = browser.get(f"{CALLBACK}?code={code}&state={state}")
    assert resp.status_code == 302 and "error=oauth_failed" in resp.headers["location"]
    sentry_sdk.flush()

    event = _event_for(sentry, "unreachable")
    _assert_absent(sentry.payload(), code, state, secret)
    frames = [frame for value in event["exception"]["values"] for frame in value["stacktrace"]["frames"]]
    assert any(frame.get("function") == "exchange_code_for_token" for frame in frames), "stack trace is kept"
    assert not any("vars" in frame for frame in frames), "callback frames keep no local variables"


def test_oauth_module_frames_lose_their_variables_in_any_event():
    """Outside a callback (e.g. an error while starting sign-in), only OAuth frames lose vars."""
    event = {
        "transaction": "/api/v1/auth/google/start",
        "exception": {
            "values": [
                {
                    "type": "RuntimeError",
                    "stacktrace": {
                        "frames": [
                            {
                                "module": "app.api.routes.auth_oauth",
                                "function": "google_oauth_start",
                                "vars": {"binding": "B"},
                            },
                            {
                                "module": "app.auth.oauth_google",
                                "function": "store_oauth_state",
                                "vars": {"state": "S"},
                            },
                            {"module": "app.services.forecast", "function": "run", "vars": {"horizon": "30"}},
                        ]
                    },
                }
            ]
        },
    }
    frames = _sentry_before_send(event, {})["exception"]["values"][0]["stacktrace"]["frames"]
    assert "vars" not in frames[0] and "vars" not in frames[1]
    assert frames[0]["function"] == "google_oauth_start"
    assert frames[2]["vars"] == {"horizon": "30"}


def test_other_requests_keep_their_query_strings(client, db_session, sentry):
    """Only OAuth callbacks are filtered; Sentry keeps the query string of anything else."""
    marker = _secret("ordinary")
    client.get(f"/api/v1/does-not-exist?q={marker}")
    sentry_sdk.flush()
    assert marker.encode() in sentry.payload()


# ── Each hook on the payload shapes it receives ─────────────────────────────


def test_before_send_filters_callback_query_and_keeps_existing_scrubbing():
    event = {
        "transaction": CALLBACK,
        "request": {
            "url": f"https://app.example.com{CALLBACK}",
            "query_string": "code=SECRETCODE&state=SECRETSTATE",
            "headers": {"Authorization": "Bearer t", "Host": "app.example.com"},
            "cookies": "heliox_google_tx=binding",
        },
        "spans": [{"op": "http.server", "data": {"http.query": "code=SECRETCODE", "url.path": CALLBACK}}],
        "breadcrumbs": {"values": [{"message": f"GET {CALLBACK}?code=SECRETCODE&state=SECRETSTATE"}]},
    }
    result = _sentry_before_send(event, {})
    text = json.dumps(result)
    assert "SECRETCODE" not in text and "SECRETSTATE" not in text
    assert result["request"]["query_string"] == "[Filtered]"
    assert result["request"]["headers"]["Authorization"] == "[Filtered]"
    assert result["request"]["cookies"] == "[Filtered]"
    assert result["request"]["url"] == f"https://app.example.com{CALLBACK}"
    assert result["transaction"] == CALLBACK


def test_query_found_by_url_in_any_nested_object():
    """A request, span or breadcrumb that names the callback loses its query fields."""
    event = {
        "transaction": "/api/v1/other",
        "request": {"url": f"http://testserver{CALLBACK}/", "query_string": "state=SECRETSTATE"},
        "contexts": {
            "trace": {"data": {"url.full": f"http://x{CALLBACK}?code=SECRETCODE", "url.query": "code=SECRETCODE"}}
        },
    }
    text = json.dumps(_sentry_redact_oauth_callback(event, {}))
    assert "SECRETCODE" not in text and "SECRETSTATE" not in text
    assert f"{CALLBACK}?[Filtered]" in text


def test_breadcrumbs_lose_callback_queries():
    http_crumb = {
        "type": "http",
        "category": "httpx",
        "data": {
            "url": f"http://testserver{CALLBACK}",
            "http.query": "code=SECRETCODE&state=SECRETSTATE",
            "method": "GET",
        },
    }
    log_crumb = {"category": "uvicorn.access", "message": f'1.2.3.4 - "GET {CALLBACK}?code=SECRETCODE HTTP/1.1" 302'}
    for crumb in (http_crumb, log_crumb):
        result = _sentry_before_breadcrumb(crumb, {})
        assert "SECRETCODE" not in json.dumps(result)
    assert _sentry_before_breadcrumb(http_crumb, {})["data"]["method"] == "GET"


def test_any_provider_callback_is_covered_and_other_paths_are_not():
    for provider in ("google", "auth0", "github"):
        crumb = {"message": f"GET /api/v1/auth/{provider}/callback?code=SECRET&state=SECRET"}
        assert "SECRET" not in json.dumps(_sentry_before_breadcrumb(crumb, {}))
    for message in (
        "GET /api/v1/costs?team=1",
        "GET /api/v1/auth/google/callbacks?x=1",
        "/api/v1/auth/google/start?x=1",
    ):
        assert _sentry_before_breadcrumb({"message": message}, {})["message"] == message


def test_both_sentry_initializers_install_every_hook(monkeypatch):
    calls = []
    monkeypatch.setattr(observability.settings, "SENTRY_DSN", "https://public@o0.ingest.sentry.io/0")
    monkeypatch.setattr(sentry_sdk, "init", lambda **kwargs: calls.append(kwargs))
    observability.init_sentry()
    observability.init_sentry_celery()
    assert len(calls) == 2
    for kwargs in calls:
        assert kwargs["before_send"] is _sentry_before_send
        assert kwargs["before_breadcrumb"] is _sentry_before_breadcrumb
        for hook in ("before_send_transaction", "before_send_span", "before_send_log"):
            assert kwargs[hook] is _sentry_redact_oauth_callback
        assert kwargs["send_default_pii"] is False
