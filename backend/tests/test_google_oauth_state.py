"""
Google OAuth transaction state: kept in Redis, consumed once, and bound to the
browser that started sign-in, so a callback link can't sign in another browser.

Google is faked and Redis is the in-memory fake from test_google_sso_hardening,
so no network or real service is used. The start route is called directly with
a stub session (see test_google_sso_hardening for why), and the cookie it sets
is copied into the "browser" (a TestClient) that continues the flow.
"""

import asyncio
import inspect
import logging
from http.cookies import SimpleCookie

import jwt
import pytest
from fastapi import HTTPException, Response
from fastapi.testclient import TestClient

from app.api.routes import auth_oauth
from app.auth import oauth_google
from app.auth.security import SECRET_KEY
from app.core import cache
from app.main import app
from test_google_sso_hardening import (  # noqa: F401  (fixtures are used by name)
    COOKIE,
    FRONTEND,
    _all_settings,
    _bound_member,
    _callback,
    _snapshot,
    _StubTeamSession,
    _team,
    client,
    environment,
)

TX_COOKIE = "heliox_google_tx"
TX_PATH = "/api/v1/auth/google"
CALLBACK = "/api/v1/auth/google/callback"


def _start_route(team):
    """Call the start route as FastAPI would; returns (state, Set-Cookie headers)."""
    response = Response()
    kwargs = {"db": _StubTeamSession(team), "request_data": auth_oauth.OAuthStartRequest(team_id=str(team.id))}
    if "response" in inspect.signature(auth_oauth.google_oauth_start).parameters:
        kwargs["response"] = response
    result = asyncio.run(auth_oauth.google_oauth_start(**kwargs))
    return result["state"], response.headers.getlist("set-cookie")


def _tx_cookie(set_cookie_headers):
    """The binding cookie: plain in HTTP development, the __Host- name over HTTPS (see test_google_oauth_callback)."""
    for header in set_cookie_headers:
        parsed = SimpleCookie()
        parsed.load(header)
        for name in (TX_COOKIE, f"__Host-{TX_COOKIE}"):
            if name in parsed:
                return parsed[name], header
    return None, None


def _start_in(browser, team):
    """Start sign-in and give `browser` whatever binding cookie the start response set."""
    state, headers = _start_route(team)
    morsel, _ = _tx_cookie(headers)
    if morsel is not None:
        browser.cookies.set(TX_COOKIE, morsel.value)
    return state


def _browser():
    """Another browser: no cookies. The `client` fixture's database override stays in effect."""
    return TestClient(app, follow_redirects=False)


def _assert_no_session(resp, db_session, before):
    assert (
        COOKIE not in resp.cookies
    ), f"VULNERABLE: a session was issued ({resp.status_code} {resp.headers.get('location')})"
    assert _snapshot(db_session) == before, "VULNERABLE: the rejected callback changed users, memberships or identities"


def _redis_entries_holding(value):
    return [k for k, v in cache._redis_client.values.items() if value in k or value in str(v)]


def _access_log_line(path):
    """A uvicorn access record for `path`, after the access logger's filters have run."""
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        0,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:5000", "GET", path, "1.1", 302),
        None,
    )
    logger = logging.getLogger("uvicorn.access")
    assert logger.filter(record), "the access log line must still be written"
    return record.getMessage()


# ── The binding cookie ─────────────────────────────────────────────────────────


def test_start_issues_an_httponly_binding_cookie(client, db_session):
    state, headers = _start_route(_team(db_session))
    morsel, raw = _tx_cookie(headers)
    assert morsel is not None, "VULNERABLE: start sets no browser-binding cookie"
    assert len(morsel.value) >= 32 and morsel.value != state, "the binding must be its own secret, not the state"
    assert morsel["httponly"], raw
    assert morsel["samesite"].lower() == "lax", raw  # Google's redirect back is a cross-site top-level GET
    assert morsel["path"] == TX_PATH, raw
    assert int(morsel["max-age"]) == 600, raw
    assert not morsel["secure"], "plain-HTTP local development keeps working"


@pytest.mark.parametrize("env", ["production", "staging"])
def test_binding_cookie_is_secure_outside_development(client, db_session, monkeypatch, env):
    for settings in _all_settings():
        monkeypatch.setattr(settings, "ENV", env)
    morsel, raw = _tx_cookie(_start_route(_team(db_session))[1])
    assert morsel is not None and morsel["secure"], f"VULNERABLE: binding cookie not Secure in {env} ({raw})"


def test_binding_cookie_is_secure_when_the_callback_is_https(client, db_session, monkeypatch):
    for settings in _all_settings():
        monkeypatch.setattr(settings, "GOOGLE_REDIRECT_URI", "https://app.example.com/api/v1/auth/google/callback")
    morsel, raw = _tx_cookie(_start_route(_team(db_session))[1])
    assert morsel is not None and morsel["secure"], raw


def test_state_lives_in_redis_with_only_a_hash_of_the_binding(client, db_session):
    state, headers = _start_route(_team(db_session))
    morsel, _ = _tx_cookie(headers)
    assert _redis_entries_holding(state), "VULNERABLE: state is not stored in Redis (process memory only)"
    assert not hasattr(oauth_google, "_state_cache"), "state must not also live in process memory"
    assert morsel is not None and not _redis_entries_holding(morsel.value), "Redis must hold a hash, never the binding"


# ── Login CSRF ─────────────────────────────────────────────────────────────────


def test_valid_login_from_the_initiating_browser(client, db_session):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    resp = _callback(client, _start_in(client, team), sub=identity.provider_user_id, email=user.email)
    assert resp.status_code == 302 and COOKIE in resp.cookies, resp.text[:200]
    assert resp.headers["location"] == f"{FRONTEND}/"
    cleared = [h for h in resp.headers.get_list("set-cookie") if h.startswith(f"{TX_COOKIE}=")]
    assert cleared and "Max-Age=0" in cleared[0] and f"Path={TX_PATH}" in cleared[0], cleared


def test_callback_opened_in_another_browser_is_rejected(client, db_session):
    # Login CSRF: the attacker starts sign-in with their own account and gets the victim to open the callback
    team = _team(db_session, "Attacker")
    attacker, identity = _bound_member(db_session, team)
    state = _start_in(client, team)  # the attacker's browser
    before = _snapshot(db_session)
    resp = _callback(_browser(), state, sub=identity.provider_user_id, email=attacker.email)
    _assert_no_session(resp, db_session, before)
    assert resp.status_code == 400


def test_missing_binding_cookie_is_rejected(client, db_session):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    state = _start_in(client, team)
    client.cookies.clear()
    before = _snapshot(db_session)
    _assert_no_session(_callback(client, state, sub=identity.provider_user_id, email=user.email), db_session, before)


def test_modified_binding_cookie_is_rejected(client, db_session):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    state = _start_in(client, team)
    client.cookies.set(TX_COOKIE, client.cookies.get(TX_COOKIE, "") + "x")
    before = _snapshot(db_session)
    _assert_no_session(_callback(client, state, sub=identity.provider_user_id, email=user.email), db_session, before)


def test_a_binding_from_another_transaction_is_rejected(client, db_session):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    victim_state = _start_in(client, team)
    attacker = _browser()
    _start_in(attacker, team)  # the attacker's own valid binding, for a different state
    before = _snapshot(db_session)
    _assert_no_session(
        _callback(attacker, victim_state, sub=identity.provider_user_id, email=user.email), db_session, before
    )


def test_a_failed_binding_check_spends_the_state(client, db_session):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    state = _start_in(client, team)
    _callback(_browser(), state, sub=identity.provider_user_id, email=user.email)  # the wrong browser
    before = _snapshot(db_session)
    _assert_no_session(_callback(client, state, sub=identity.provider_user_id, email=user.email), db_session, before)


# ── Expiry, replay, concurrency, restart ───────────────────────────────────────


def test_state_is_stored_with_a_ten_minute_expiry(client, db_session, monkeypatch):
    calls = []
    original = cache._redis_client.setex
    monkeypatch.setattr(
        cache._redis_client, "setex", lambda key, seconds, value: calls.append(seconds) or original(key, seconds, value)
    )
    _start_route(_team(db_session))
    assert calls == [600], calls


def test_expired_state_is_rejected(client, db_session):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    state = _start_in(client, team)
    for key in _redis_entries_holding(state):  # what Redis does when the TTL runs out
        del cache._redis_client.values[key]
    before = _snapshot(db_session)
    _assert_no_session(_callback(client, state, sub=identity.provider_user_id, email=user.email), db_session, before)


def test_replayed_state_is_rejected_even_with_the_original_binding(client, db_session):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    state = _start_in(client, team)
    binding = client.cookies.get(TX_COOKIE)
    assert COOKIE in _callback(client, state, sub=identity.provider_user_id, email=user.email).cookies
    replay = _browser()
    replay.cookies.set(TX_COOKIE, binding or "")
    before = _snapshot(db_session)
    _assert_no_session(_callback(replay, state, sub=identity.provider_user_id, email=user.email), db_session, before)


def test_concurrent_sign_ins_in_separate_browsers_each_complete(client, db_session):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    other = _browser()
    first, second = _start_in(client, team), _start_in(other, team)
    assert COOKIE in _callback(other, second, sub=identity.provider_user_id, email=user.email).cookies
    assert COOKIE in _callback(client, first, sub=identity.provider_user_id, email=user.email).cookies


def test_a_newer_sign_in_in_the_same_browser_supersedes_the_older_one(client, db_session):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    older = _start_in(client, team)
    newer = _start_in(client, team)  # the browser now holds only the newer binding
    before = _snapshot(db_session)
    _assert_no_session(_callback(client, older, sub=identity.provider_user_id, email=user.email), db_session, before)
    assert COOKIE in _callback(client, newer, sub=identity.provider_user_id, email=user.email).cookies


def test_state_needs_no_process_memory(client, db_session):
    # A restart, or the callback landing on another worker: only Redis is shared
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    state = _start_in(client, team)
    getattr(oauth_google, "_state_cache", {}).clear()
    resp = _callback(client, state, sub=identity.provider_user_id, email=user.email)
    assert COOKIE in resp.cookies, f"state was lost without process memory ({resp.status_code})"


def test_consumption_is_a_single_atomic_getdel(client, db_session, monkeypatch):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    state = _start_in(client, team)
    calls = []
    fake = cache._redis_client
    for name in ("get", "getdel", "delete"):
        original = getattr(fake, name, None)
        if original is not None:
            monkeypatch.setattr(fake, name, lambda *a, _n=name, _o=original: calls.append(_n) or _o(*a))
    assert COOKIE in _callback(client, state, sub=identity.provider_user_id, email=user.email).cookies
    assert "getdel" in calls, f"state must be consumed with one GETDEL, saw {calls}"


# ── Redis failure ──────────────────────────────────────────────────────────────


def _redis_down():
    raise HTTPException(status_code=503, detail="Cache service unavailable. Please try again shortly.")


def test_start_fails_closed_when_redis_is_unavailable(client, db_session, monkeypatch):
    monkeypatch.setattr(oauth_google, "require_redis", _redis_down, raising=False)
    try:
        _, headers = _start_route(_team(db_session))
    except HTTPException as refused:
        assert refused.status_code == 503
    else:
        pytest.fail(f"VULNERABLE: start created a transaction without Redis ({headers})")


def test_callback_fails_closed_when_redis_is_unavailable(client, db_session, monkeypatch):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    state = _start_in(client, team)
    monkeypatch.setattr(oauth_google, "require_redis", _redis_down, raising=False)
    before = _snapshot(db_session)
    resp = _callback(client, state, sub=identity.provider_user_id, email=user.email)
    _assert_no_session(resp, db_session, before)
    assert resp.status_code == 503, resp.status_code


# ── Invalid parameters, logs and the issued session ────────────────────────────


@pytest.mark.parametrize(
    "query",
    ["", "?code=c", "?state=s", "?code=c&state=", "?code=c&state=not-a-real-state", "?code=c&state=" + "A" * 5000],
)
def test_invalid_callback_parameters_issue_no_session(client, db_session, query):
    client.cookies.set(TX_COOKIE, "some-binding")
    before = _snapshot(db_session)
    resp = client.get(f"{CALLBACK}{query}")
    assert resp.status_code in (400, 422), resp.text[:200]
    _assert_no_session(resp, db_session, before)


def test_state_and_code_stay_out_of_application_logs(client, db_session, caplog):
    caplog.set_level(logging.DEBUG)
    team = _team(db_session)
    _start_in(client, team)
    client.get(f"{CALLBACK}?code=secret-code-123&state=secret-state-456")
    app_messages = " ".join(r.getMessage() for r in caplog.records if r.name.startswith("app"))
    assert "secret-state-456" not in app_messages and "secret-code-123" not in app_messages, app_messages


def test_access_log_redacts_the_callback_query():
    line = _access_log_line(f"{CALLBACK}?code=secret-code-123&state=secret-state-456")
    assert "secret-code-123" not in line and "secret-state-456" not in line, line
    assert CALLBACK in line


def test_access_log_redaction_leaves_other_requests_alone():
    assert "/api/v1/costs?team=1" in _access_log_line("/api/v1/costs?team=1")


def test_issued_session_has_the_expected_claims_and_cookie(client, db_session):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    resp = _callback(client, _start_in(client, team), sub=identity.provider_user_id, email=user.email)
    claims = jwt.decode(resp.cookies[COOKIE], SECRET_KEY, algorithms=["HS256"], options={"require": ["exp", "sub"]})
    assert claims["sub"] == user.email
    session_header = next(h for h in resp.headers.get_list("set-cookie") if h.startswith(f"{COOKIE}="))
    assert "HttpOnly" in session_header and "SameSite=strict" in session_header and "Path=/" in session_header
