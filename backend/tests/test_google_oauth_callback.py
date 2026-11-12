"""
Google OAuth callback outcomes (S4): every outcome drops the browser-binding
cookie; a Google error (the user cancelling) returns to /login only after the
state and binding check; and over HTTPS the binding cookie is a __Host- cookie.

The browser is a TestClient whose cookie jar takes the start route's real
Set-Cookie headers, so jar contents after a callback show what a browser keeps.
HTTPS configurations use an https:// client, since browsers (and the jar) send
Secure cookies only over HTTPS. Google is faked and Redis is the in-memory fake.
"""

import logging
from http.cookies import SimpleCookie
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.auth import oauth_google
from app.core import cache
from app.main import app
from test_google_oauth_state import _start_route
from test_google_sso_hardening import (  # noqa: F401  (fixtures are used by name)
    COOKIE,
    FRONTEND,
    _all_settings,
    _bound_member,
    _callback,
    _snapshot,
    _team,
    client,
    environment,
)

CALLBACK = "/api/v1/auth/google/callback"
TX_COOKIE = "heliox_google_tx"
HOST_COOKIE = "__Host-heliox_google_tx"
TX_PATH = "/api/v1/auth/google"
SECRET_CODE = "CODE-s4-secret"
SECRET_DESCRIPTION = "DESCRIPTION-s4-secret"


# ── Helpers ───────────────────────────────────────────────────────────────────


def _configure(monkeypatch, env, https_callback=False):
    origin = "https://app.example.com" if https_callback else "http://localhost:8000"
    for settings in _all_settings():
        monkeypatch.setattr(settings, "ENV", env)
        monkeypatch.setattr(settings, "GOOGLE_REDIRECT_URI", f"{origin}{CALLBACK}")


def _browser(https=False):
    """A browser with no cookies. The `client` fixture's database override stays in effect."""
    return TestClient(app, follow_redirects=False, base_url="https://testserver" if https else "http://testserver")


def _store_set_cookies(browser, headers):
    """Let `browser` process Set-Cookie headers from the start route, as a browser would."""
    url = f"{str(browser.base_url).rstrip('/')}{TX_PATH}/start"
    browser.cookies.extract_cookies(
        httpx.Response(200, headers=[("set-cookie", h) for h in headers], request=httpx.Request("POST", url))
    )


def _start_in(browser, team):
    state, headers = _start_route(team)
    _store_set_cookies(browser, headers)
    return state, headers


def _tx_cookies_held(browser):
    return [cookie.name for cookie in browser.cookies.jar if cookie.name in (TX_COOKIE, HOST_COOKIE)]


def _deletions(resp):
    """{name: morsel} for every Set-Cookie that expires a binding cookie."""
    found = {}
    for header in resp.headers.get_list("set-cookie"):
        parsed = SimpleCookie()
        parsed.load(header)
        for name, morsel in parsed.items():
            if name in (TX_COOKIE, HOST_COOKIE) and morsel["max-age"] == "0":
                found[name] = morsel
    return found


def _assert_dropped(resp, browser, name=TX_COOKIE, path=TX_PATH, secure=False):
    deleted = _deletions(resp)
    assert name in deleted, f"binding cookie not cleared on {resp.status_code}: {resp.headers.get_list('set-cookie')}"
    assert deleted[name]["path"] == path and bool(deleted[name]["secure"]) == secure, deleted[name].OutputString()
    assert not deleted[name]["domain"], "a Domain attribute would not match the cookie"
    assert _tx_cookies_held(browser) == [], f"the browser still holds {_tx_cookies_held(browser)}"


def _assert_no_session(resp, db_session, before):
    assert COOKIE not in resp.cookies, f"VULNERABLE: a session was issued ({resp.status_code})"
    assert _snapshot(db_session) == before, "VULNERABLE: the callback changed users, memberships or identities"


def _login_redirect(resp):
    """The /login query of a redirect to the configured frontend."""
    assert resp.status_code == 302, resp.text[:200]
    location = urlparse(resp.headers["location"])
    assert f"{location.scheme}://{location.netloc}" == FRONTEND and location.path == "/login", resp.headers["location"]
    return parse_qs(location.query)


def _provider_callback(browser, query):
    """A callback where any token exchange is recorded: Google errors must never reach it."""
    with (
        patch("app.api.routes.auth_oauth.exchange_code_for_token", new_callable=AsyncMock) as exchange,
        patch("app.api.routes.auth_oauth.get_google_userinfo", new_callable=AsyncMock),
    ):
        resp = browser.get(f"{CALLBACK}?{query}")
    return resp, exchange


def _state_stored(state):
    return f"google:oauth_state:{state}" in cache._redis_client.values


# ── Cookie cleanup on every callback outcome ──────────────────────────────────


def test_successful_callback_issues_a_session_and_drops_the_binding(client, db_session):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    browser = _browser()
    state, _ = _start_in(browser, team)
    assert _tx_cookies_held(browser) == [TX_COOKIE]
    resp = _callback(browser, state, sub=identity.provider_user_id, email=user.email)
    assert resp.status_code == 302 and resp.headers["location"] == f"{FRONTEND}/"
    assert COOKIE in resp.cookies
    _assert_dropped(resp, browser)


def test_failed_callback_drops_the_binding(client, db_session):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    browser = _browser()
    state, _ = _start_in(browser, team)
    before = _snapshot(db_session)
    resp = _callback(
        browser, state, sub=identity.provider_user_id, email=user.email, exchange_error=RuntimeError("down")
    )
    assert _login_redirect(resp) == {"error": ["oauth_failed"]}
    _assert_no_session(resp, db_session, before)
    _assert_dropped(resp, browser)


@pytest.mark.parametrize(
    "case",
    ["missing_state", "empty_state", "unknown_state", "expired_state", "oversized_state", "missing_binding"],
)
def test_rejected_state_returns_400_and_drops_the_binding(client, db_session, case):
    team = _team(db_session)
    _bound_member(db_session, team)
    browser = _browser()
    state, _ = _start_in(browser, team)
    query = {
        "missing_state": "code=x",
        "empty_state": "code=x&state=",
        "unknown_state": "code=x&state=not-a-real-state",
        "expired_state": f"code=x&state={state}",
        "oversized_state": "code=x&state=" + "A" * 5000,
        "missing_binding": f"code=x&state={state}",
    }[case]
    if case == "expired_state":
        del cache._redis_client.values[f"google:oauth_state:{state}"]  # what Redis does when the TTL runs out
    if case == "missing_binding":
        browser.cookies.clear()
        _store_set_cookies(browser, [f"{TX_COOKIE}=; Path={TX_PATH}"])  # present but empty
    before = _snapshot(db_session)
    resp, exchange = _provider_callback(browser, query)
    assert resp.status_code == 400 and resp.json() == {"detail": "Invalid or expired OAuth state"}
    exchange.assert_not_called()
    _assert_no_session(resp, db_session, before)
    _assert_dropped(resp, browser)


def test_replayed_state_is_rejected_and_drops_the_binding(client, db_session):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    browser = _browser()
    state, headers = _start_in(browser, team)
    assert COOKIE in _callback(browser, state, sub=identity.provider_user_id, email=user.email).cookies
    replay = _browser()
    _store_set_cookies(replay, headers)  # the original binding cookie again
    before = _snapshot(db_session)
    resp = _callback(replay, state, sub=identity.provider_user_id, email=user.email)
    assert resp.status_code == 400
    _assert_no_session(resp, db_session, before)
    _assert_dropped(resp, replay)


def test_callback_in_another_browser_is_rejected_and_drops_that_browsers_binding(client, db_session):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    owner, other = _browser(), _browser()
    state, _ = _start_in(owner, team)
    _start_in(other, team)  # a valid binding, but for another transaction
    before = _snapshot(db_session)
    resp = _callback(other, state, sub=identity.provider_user_id, email=user.email)
    assert resp.status_code == 400
    _assert_no_session(resp, db_session, before)
    _assert_dropped(resp, other)
    assert not _state_stored(state), "a failed binding check must still spend the state"


def test_corrupt_team_binding_returns_400_and_drops_the_binding(client, db_session):
    team = _team(db_session)
    browser = _browser()
    state, _ = _start_in(browser, team)
    key = f"google:oauth_state:{state}"
    cache._redis_client.values[key] = cache._redis_client.values[key].replace(str(team.id), "not-a-uuid")
    before = _snapshot(db_session)
    resp, exchange = _provider_callback(browser, f"code=x&state={state}")
    assert resp.status_code == 400 and resp.json() == {"detail": "Invalid OAuth team binding"}
    exchange.assert_not_called()
    _assert_no_session(resp, db_session, before)
    _assert_dropped(resp, browser)


def test_redis_unavailable_returns_503_and_drops_the_binding(client, db_session, monkeypatch):
    team = _team(db_session)
    browser = _browser()
    state, _ = _start_in(browser, team)

    def _down():
        raise HTTPException(status_code=503, detail="Cache service unavailable. Please try again shortly.")

    monkeypatch.setattr(oauth_google, "require_redis", _down)
    before = _snapshot(db_session)
    resp, exchange = _provider_callback(browser, f"code=x&state={state}")
    assert resp.status_code == 503 and "unavailable" in resp.json()["detail"]
    exchange.assert_not_called()
    _assert_no_session(resp, db_session, before)
    _assert_dropped(resp, browser)


# ── Google error responses (user cancelled, provider errors) ──────────────────


def test_user_cancelling_at_google_returns_to_login(client, db_session):
    team = _team(db_session)
    _bound_member(db_session, team)
    browser = _browser()
    state, _ = _start_in(browser, team)
    before = _snapshot(db_session)
    resp, exchange = _provider_callback(
        browser, f"error=access_denied&error_description={SECRET_DESCRIPTION}&state={state}"
    )
    assert _login_redirect(resp) == {"error": ["oauth_cancelled"]}
    exchange.assert_not_called()
    _assert_no_session(resp, db_session, before)
    _assert_dropped(resp, browser)
    assert not _state_stored(state), "a cancelled transaction is consumed"


def test_a_code_alongside_an_error_is_never_exchanged(client, db_session):
    team = _team(db_session)
    browser = _browser()
    state, _ = _start_in(browser, team)
    before = _snapshot(db_session)
    resp, exchange = _provider_callback(browser, f"code={SECRET_CODE}&error=access_denied&state={state}")
    assert _login_redirect(resp) == {"error": ["oauth_cancelled"]}
    exchange.assert_not_called()
    _assert_no_session(resp, db_session, before)


def test_valid_state_without_code_or_error_returns_to_login(client, db_session):
    team = _team(db_session)
    browser = _browser()
    state, _ = _start_in(browser, team)
    before = _snapshot(db_session)
    resp, exchange = _provider_callback(browser, f"state={state}")
    assert _login_redirect(resp) == {"error": ["oauth_failed"]}
    exchange.assert_not_called()
    _assert_no_session(resp, db_session, before)
    _assert_dropped(resp, browser)
    assert not _state_stored(state)


@pytest.mark.parametrize(
    "query",
    ["error=access_denied", "error=access_denied&state=", "error=access_denied&state=forged-state"],
    ids=["missing_state", "empty_state", "invalid_state"],
)
def test_provider_error_without_a_valid_state_is_rejected(client, db_session, query):
    """A cancellation is only honoured for a transaction this browser started: no redirect otherwise."""
    team = _team(db_session)
    browser = _browser()
    _start_in(browser, team)
    before = _snapshot(db_session)
    resp, exchange = _provider_callback(browser, query)
    assert resp.status_code == 400 and "location" not in resp.headers
    exchange.assert_not_called()
    _assert_no_session(resp, db_session, before)
    _assert_dropped(resp, browser)


def test_provider_error_from_another_browser_is_rejected_and_spends_the_state(client, db_session):
    team = _team(db_session)
    owner = _browser()
    state, _ = _start_in(owner, team)
    resp, _ = _provider_callback(_browser(), f"error=access_denied&state={state}")
    assert resp.status_code == 400 and "location" not in resp.headers
    # The owner can no longer use the transaction either: the failed check consumed it
    resp, _ = _provider_callback(owner, f"error=access_denied&state={state}")
    assert resp.status_code == 400


def test_a_repeated_cancellation_is_rejected(client, db_session):
    team = _team(db_session)
    browser = _browser()
    state, headers = _start_in(browser, team)
    first, _ = _provider_callback(browser, f"error=access_denied&state={state}")
    assert _login_redirect(first) == {"error": ["oauth_cancelled"]}
    _store_set_cookies(browser, headers)  # even with the binding cookie restored
    second, _ = _provider_callback(browser, f"error=access_denied&state={state}")
    assert second.status_code == 400
    _assert_dropped(second, browser)


@pytest.mark.parametrize(
    "error",
    ["server_error", "temporarily_unavailable", "admin_policy_enforced", "made_up_error", "<script>alert(1)</script>"],
)
def test_other_provider_errors_return_a_fixed_failure_code(client, db_session, error):
    team = _team(db_session)
    browser = _browser()
    state, _ = _start_in(browser, team)
    before = _snapshot(db_session)
    resp, exchange = _provider_callback(browser, urlencode({"error": error, "state": state}))
    assert _login_redirect(resp) == {"error": ["oauth_failed"]}
    exchange.assert_not_called()
    _assert_no_session(resp, db_session, before)
    _assert_dropped(resp, browser)


def test_no_oauth_values_reach_the_redirect_or_the_logs(client, db_session, caplog):
    caplog.set_level(logging.DEBUG)
    team = _team(db_session)
    browser = _browser()
    state, _ = _start_in(browser, team)
    odd_error = f"unexpected-{SECRET_CODE}"
    query = urlencode(
        {
            "error": odd_error,
            "error_description": SECRET_DESCRIPTION,
            "error_uri": f"https://evil.example/{SECRET_DESCRIPTION}",
            "code": SECRET_CODE,
            "state": state,
        }
    )
    resp, _ = _provider_callback(browser, query)
    location = resp.headers["location"]
    assert _login_redirect(resp) == {"error": ["oauth_failed"]}
    app_logs = " ".join(r.getMessage() for r in caplog.records if r.name.startswith("app"))
    for value in (state, odd_error, SECRET_CODE, SECRET_DESCRIPTION, "evil.example"):
        assert value not in location, f"LEAK in redirect: {value}"
        assert value not in app_logs, f"LEAK in logs: {value}"
    assert "Google returned an OAuth error: unrecognized" in app_logs


def test_a_known_provider_error_is_logged_by_its_code_only(client, db_session, caplog):
    caplog.set_level(logging.INFO)
    team = _team(db_session)
    browser = _browser()
    state, _ = _start_in(browser, team)
    _provider_callback(browser, f"error=access_denied&error_description={SECRET_DESCRIPTION}&state={state}")
    messages = [r.getMessage() for r in caplog.records if r.name == "app.api.routes.auth_oauth"]
    assert "Google returned an OAuth error: access_denied" in messages
    assert not any(SECRET_DESCRIPTION in m or state in m for m in messages)


# ── Cookie naming per configuration ───────────────────────────────────────────


def _issued(headers):
    for header in headers:
        parsed = SimpleCookie()
        parsed.load(header)
        for name in (TX_COOKIE, HOST_COOKIE):
            if name in parsed:
                return name, parsed[name], header
    raise AssertionError(f"no binding cookie in {headers}")


def test_plain_http_development_keeps_the_path_scoped_cookie(client, db_session, monkeypatch):
    _configure(monkeypatch, "dev")
    name, morsel, raw = _issued(_start_route(_team(db_session))[1])
    assert name == TX_COOKIE and morsel["path"] == TX_PATH and not morsel["secure"], raw
    assert morsel["httponly"] and morsel["samesite"].lower() == "lax" and not morsel["domain"], raw


@pytest.mark.parametrize(
    "env,https_callback",
    [("production", True), ("staging", True), ("production", False), ("staging", False), ("dev", True)],
    ids=["production", "staging", "production-http-uri", "staging-http-uri", "dev-over-https"],
)
def test_https_configurations_issue_a_host_prefixed_cookie(client, db_session, monkeypatch, env, https_callback):
    _configure(monkeypatch, env, https_callback)
    name, morsel, raw = _issued(_start_route(_team(db_session))[1])
    assert name == HOST_COOKIE, raw
    # What browsers require of a __Host- cookie, plus what the binding needs
    assert morsel["secure"] and morsel["path"] == "/" and not morsel["domain"], raw
    assert morsel["httponly"] and morsel["samesite"].lower() == "lax" and morsel["max-age"] == "600", raw


@pytest.mark.parametrize("env,https_callback", [("dev", False), ("dev", True), ("staging", True), ("production", True)])
def test_start_and_callback_use_one_cookie_policy(client, db_session, monkeypatch, env, https_callback):
    _configure(monkeypatch, env, https_callback)
    name, morsel, _ = _issued(_start_route(_team(db_session))[1])
    assert (name, morsel["path"], bool(morsel["secure"])) == (
        oauth_google.tx_cookie_name(),
        oauth_google.tx_cookie_path(),
        oauth_google.tx_cookie_secure(),
    )


def test_production_sign_in_completes_and_drops_the_host_cookie(client, db_session, monkeypatch):
    _configure(monkeypatch, "production", https_callback=True)
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    browser = _browser(https=True)
    state, _ = _start_in(browser, team)
    assert _tx_cookies_held(browser) == [HOST_COOKIE]
    resp = _callback(browser, state, sub=identity.provider_user_id, email=user.email)
    assert resp.status_code == 302 and COOKIE in resp.cookies, resp.text[:200]
    _assert_dropped(resp, browser, name=HOST_COOKIE, path="/", secure=True)
    legacy = _deletions(resp).get(TX_COOKIE)
    assert legacy is not None and legacy["path"] == TX_PATH, "a cookie from before the rename is dropped too"


def test_production_cancellation_drops_the_host_cookie(client, db_session, monkeypatch):
    _configure(monkeypatch, "production", https_callback=True)
    team = _team(db_session)
    browser = _browser(https=True)
    state, _ = _start_in(browser, team)
    resp, _ = _provider_callback(browser, f"error=access_denied&state={state}")
    assert _login_redirect(resp) == {"error": ["oauth_cancelled"]}
    _assert_dropped(resp, browser, name=HOST_COOKIE, path="/", secure=True)


def test_production_rejected_state_drops_the_host_cookie(client, db_session, monkeypatch):
    _configure(monkeypatch, "production", https_callback=True)
    team = _team(db_session)
    browser = _browser(https=True)
    _start_in(browser, team)
    resp, _ = _provider_callback(browser, "code=x&state=forged-state")
    assert resp.status_code == 400
    _assert_dropped(resp, browser, name=HOST_COOKIE, path="/", secure=True)


def test_production_never_accepts_the_unprefixed_cookie(client, db_session, monkeypatch):
    """No fallback: the old name, which a sibling subdomain could plant, is never a binding over HTTPS."""
    _configure(monkeypatch, "production", https_callback=True)
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    binding = oauth_google.new_browser_binding()
    _, state = oauth_google.build_google_auth_url(
        team_id=str(team.id), redirect_uri=oauth_google.settings.GOOGLE_REDIRECT_URI, binding=binding
    )
    browser = _browser(https=True)
    browser.cookies.set(TX_COOKIE, binding)  # the correct binding, under the unprefixed name
    before = _snapshot(db_session)
    resp = _callback(browser, state, sub=identity.provider_user_id, email=user.email)
    assert resp.status_code == 400
    _assert_no_session(resp, db_session, before)
