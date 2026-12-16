"""
HLX-119: a signed-in user links their own Google account, and nobody else's way in changes.

Google is faked and Redis is in memory, as in test_google_sso_hardening, whose helpers are used here.
"""

import json
from urllib.parse import parse_qs, urlparse

import pytest

from app.core import cache
from app.core.security import create_access_token
from app.models.audit_log import AuditLog
from app.models.oauth_identity import OAuthIdentity
from app.models.team_member import TeamMember
from fake_redis import FakeRedis as LoginFakeRedis
from test_google_sso_hardening import (  # noqa: F401  (fixtures are used by name)
    COOKIE,
    FRONTEND,
    _all_settings,
    _bind,
    _bound_member,
    _callback,
    _member,
    _sign_in,
    _snapshot,
    _start,
    _team,
    _user,
    client,
    environment,
)

LINK = "/api/v1/auth/google/link"
PASSWORD = "Pass-1-word"  # set by _user


class FakeRedis(LoginFakeRedis):
    """The sign-in throttle's fake, plus what Google transactions use."""

    def getdel(self, key):
        value = self.get(key)
        self.delete(key)
        return value

    @property
    def values(self):
        return self.store


@pytest.fixture(autouse=True)
def redis(environment, monkeypatch):  # noqa: F811
    monkeypatch.setattr(cache, "_redis_client", FakeRedis())


def _auth(user):
    return {"Authorization": f"Bearer {create_access_token({'sub': user.email})}"}


def _begin(client, user, password=PASSWORD):
    """Start linking; returns the response, with the browser's transaction cookie kept by `client`."""
    client.cookies.set(COOKIE, create_access_token({"sub": user.email}))  # the callback needs the session
    return client.post(f"{LINK}/start", headers=_auth(user), json={"password": password})


def _state(started):
    assert started.status_code == 200, started.text
    return parse_qs(urlparse(started.json()["auth_url"]).query)["state"][0]


def _result(resp):
    """The code the settings page gets. Linking never issues a session."""
    assert COOKIE not in resp.cookies, "VULNERABLE: linking issued a session"
    assert resp.status_code == 302, resp.text[:200]
    location = urlparse(resp.headers["location"])
    assert (f"{location.scheme}://{location.netloc}", location.path) == (FRONTEND, "/settings")
    return parse_qs(location.query)["google"][0]


@pytest.fixture
def member(db_session):
    team = _team(db_session)
    user = _user(db_session)
    _member(db_session, user, team)
    return user, team


def test_link_then_sign_in_then_unlink(client, db_session, member):
    user, team = member
    assert client.get(LINK, headers=_auth(user)).json() == {
        "linked": False,
        "google_email": None,
        "can_link": True,
        "reason": None,
    }

    # The Google address differs from the Heliox one: the user chose it while signed in
    resp = _callback(client, _state(_begin(client, user)), sub="g-1", email="personal@gmail.com")
    assert _result(resp) == "linked"
    link = db_session.query(OAuthIdentity).one()
    assert (link.user_id, link.team_id, link.provider_user_id) == (user.id, team.id, "g-1")
    assert link.access_token_encrypted is None and link.refresh_token_encrypted is None
    status = client.get(LINK, headers=_auth(user)).json()
    assert (status["linked"], status["google_email"]) == (True, "personal@gmail.com")

    signed_in = _sign_in(client, team, sub="g-1", email="personal@gmail.com")
    assert signed_in.headers["location"] == f"{FRONTEND}/" and COOKIE in signed_in.cookies

    client.cookies.clear()
    assert client.delete(LINK, headers=_auth(user)).status_code == 204
    assert client.delete(LINK, headers=_auth(user)).status_code == 204  # nothing left to remove
    refused = _sign_in(client, team, sub="g-1", email="personal@gmail.com")
    assert "sso_account_not_linked" in refused.headers["location"] and COOKIE not in refused.cookies
    actions = [row.action for row in db_session.query(AuditLog).order_by(AuditLog.created_at)]
    assert sorted(actions) == ["google_account_linked", "google_account_unlinked"]


def test_linking_needs_a_session_and_the_password(client, db_session, member):
    user, _ = member
    for call in (client.get(LINK), client.delete(LINK), client.post(f"{LINK}/start", json={"password": PASSWORD})):
        assert call.status_code == 401
    assert _begin(client, user, password="wrong").status_code == 403
    assert not any(key.startswith("google:oauth_state:") for key in cache._redis_client.values)


def test_password_guesses_are_limited_like_sign_in(client, member):
    user, _ = member
    codes = [_begin(client, user, password=f"guess-{n}").status_code for n in range(12)]
    assert codes[0] == 403 and codes[-1] == 429
    assert _begin(client, user).status_code == 429  # the right password is refused too


def test_a_google_account_with_a_colleagues_email_links_only_to_the_signed_in_user(client, db_session, member):
    user, team = member
    colleague = _user(db_session, email="colleague@example.com")
    _member(db_session, colleague, team)
    assert _result(_callback(client, _state(_begin(client, user)), sub="g-2", email=colleague.email)) == "linked"
    assert db_session.query(OAuthIdentity).one().user_id == user.id


def test_a_linked_google_account_is_never_moved(client, db_session, member):
    user, team = member
    _bound_member(db_session, team, sub="taken-here")
    _bound_member(db_session, _team(db_session, "Other"), sub="taken-elsewhere")
    for sub in ("taken-here", "taken-elsewhere"):
        before = _snapshot(db_session)
        resp = _callback(client, _state(_begin(client, user)), sub=sub, email="x@example.com")
        assert _result(resp) == "sso_identity_conflict"
        assert _snapshot(db_session) == before


def test_a_user_has_one_link_at_most(client, db_session, member):
    user, team = member
    state = _state(_begin(client, user))
    _bind(db_session, user, team, "first")  # linked in another tab meanwhile
    before = _snapshot(db_session)
    assert _result(_callback(client, state, sub="second", email="x@example.com")) == "already_linked"
    assert _snapshot(db_session) == before
    assert _begin(client, user).status_code == 409


def test_another_browser_cannot_finish_the_link(client, db_session, member):
    user, _ = member
    state = _state(_begin(client, user))
    before = _snapshot(db_session)
    client.cookies.clear()
    resp = _callback(client, state, sub="g-3", email="x@example.com")
    assert resp.status_code == 400 and _snapshot(db_session) == before


def test_a_link_state_works_once(client, db_session, member):
    user, _ = member
    started = _begin(client, user)
    cookies = dict(client.cookies)
    assert _result(_callback(client, _state(started), sub="g-4", email="x@example.com")) == "linked"
    client.cookies.update(cookies)
    assert _callback(client, _state(started), sub="g-5", email="x@example.com").status_code == 400
    assert db_session.query(OAuthIdentity).count() == 1


def test_a_sign_in_state_never_links(client, db_session, member):
    user, team = member
    before = _snapshot(db_session)
    state = _start(client, team)
    assert "link_user_id" not in json.loads(cache._redis_client.values[f"google:oauth_state:{state}"])
    resp = _callback(client, state, sub="g-6", email=user.email)
    assert "sso_account_not_linked" in resp.headers["location"] and _snapshot(db_session) == before


@pytest.mark.parametrize("verified", [False, None, "true", 1])
def test_an_unverified_google_email_is_refused(client, db_session, member, verified):
    user, _ = member
    before = _snapshot(db_session)
    resp = _callback(client, _state(_begin(client, user)), sub="g-7", email="x@example.com", verified=verified)
    assert _result(resp) == "email_not_verified" and _snapshot(db_session) == before


def test_the_teams_domain_rule_applies(client, db_session, member, monkeypatch):
    user, team = member
    asked = []
    # SQLite cannot store the domain list, so the rule itself (tested elsewhere) is replaced
    monkeypatch.setattr(
        "app.auth.oauth_google.check_domain_allowed", lambda email, of: asked.append((email, of.id)) or False
    )
    before = _snapshot(db_session)
    resp = _callback(client, _state(_begin(client, user)), sub="g-9", email="x@gmail.com")
    assert _result(resp) == "domain_not_allowed" and _snapshot(db_session) == before
    assert asked == [("x@gmail.com", team.id)]


def test_users_who_could_not_sign_in_with_the_link_are_told_why(client, db_session, member, monkeypatch):
    user, team = member

    def reason():
        assert _begin(client, user).status_code in (409, 503)
        return client.get(LINK, headers=_auth(user)).json()["reason"]

    team.sso_enabled = False
    db_session.commit()
    assert reason() == "sso_not_enabled"
    team.sso_enabled = True
    db_session.commit()

    _member(db_session, user, _team(db_session, "Second"))
    assert reason() == "sso_multi_team_unsupported"
    db_session.query(TeamMember).filter(TeamMember.user_id == user.id).delete()
    db_session.commit()
    assert reason() == "sso_team_access_denied"

    for settings in _all_settings():
        monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "")
    assert reason() == "not_configured"


def test_changes_made_while_at_google_are_respected(client, db_session, member):
    user, team = member
    state = _state(_begin(client, user))
    user.is_active = False
    db_session.commit()
    # A disabled account's session counts as signed out
    assert _result(_callback(client, state, sub="g-8", email="x@example.com")) == "session_changed"
    assert db_session.query(OAuthIdentity).count() == 0

    user.is_active = True
    db_session.commit()
    state = _state(_begin(client, user))
    db_session.query(TeamMember).filter(TeamMember.user_id == user.id).delete()
    _member(db_session, user, _team(db_session, "New team"))
    assert _result(_callback(client, state, sub="g-8", email="x@example.com")) == "sso_team_access_denied"
    assert db_session.query(OAuthIdentity).count() == 0


def test_cancelling_at_google_returns_to_settings(client, member):
    user, _ = member
    state = _state(_begin(client, user))
    assert _result(client.get(f"/api/v1/auth/google/callback?error=access_denied&state={state}")) == "oauth_cancelled"
    assert _result(
        _callback(client, _state(_begin(client, user)), sub="s", email="e@example.com", exchange_error=Exception("x"))
    ) == ("oauth_failed")


def test_cookie_sessions_need_the_csrf_token_to_change_a_link(client, member, monkeypatch):
    """Google's sign-in start skips the CSRF check; these must not."""
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "CSRF_PROTECTION_ENABLED", True)
    user, _ = member
    client.cookies.set(COOKIE, create_access_token({"sub": user.email}))
    for call in (client.delete(LINK), client.post(f"{LINK}/start", json={"password": PASSWORD})):
        assert call.status_code == 403 and "CSRF" in call.text

    client.cookies.set("heliox_csrf", "token")
    assert client.delete(LINK, headers={"X-CSRF-Token": "token"}).status_code == 204


@pytest.mark.parametrize("now_signed_in", ["nobody", "a colleague"])
def test_the_session_must_still_be_the_one_that_started(client, db_session, member, now_signed_in):
    user, team = member
    state = _state(_begin(client, user))
    client.cookies.delete(COOKIE)
    if now_signed_in == "a colleague":
        colleague = _user(db_session, email="colleague@example.com")
        _member(db_session, colleague, team)
        client.cookies.set(COOKIE, create_access_token({"sub": colleague.email}))
    before = _snapshot(db_session)
    assert _result(_callback(client, state, sub="g-10", email="x@example.com")) == "session_changed"
    assert _snapshot(db_session) == before


def test_a_password_reset_removes_the_link(client, db_session, member):
    from app.crud.user import user as crud_user

    user, team = member
    _bind(db_session, user, team, "g-11")
    other, _ = _bound_member(db_session, team, sub="someone-else")
    token = crud_user.create_password_reset_token(db_session, user=user)
    resp = client.post("/api/v1/auth/reset-password", json={"token": token, "new_password": "New-pass-2-word"})
    assert resp.status_code == 200, resp.text
    assert [row.user_id for row in db_session.query(OAuthIdentity)] == [other.id]


def test_nothing_is_linked_or_unlinked_without_its_audit_entry(client, db_session, member, monkeypatch):
    user, team = member

    def broken(*args, **kwargs):
        raise RuntimeError("audit log unavailable")

    monkeypatch.setattr("app.api.routes.auth_oauth.record_audit_event", broken)
    before = _snapshot(db_session)
    assert _result(_callback(client, _state(_begin(client, user)), sub="g-12", email="x@example.com")) == "oauth_failed"
    assert _snapshot(db_session) == before
