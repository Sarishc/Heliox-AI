"""
Google SSO must sign in only an established Google identity, into the team it is
bound to, for a user who is still an active member of that team and no other.

Google is faked (token exchange and userinfo are patched). The database is the
isolated in-memory SQLite from conftest, and Redis is an in-memory fake, so no
network or real service is used. Every rejection test also checks that no
session, user, membership or identity change was made.
"""

import asyncio
import json
from datetime import datetime
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

import httpx
import pytest
from fastapi import Response
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import set_committed_value

from app.auth import oauth_google
from app.auth.security import get_password_hash
from app.core import cache
from app.core.config import get_settings
from app.core.db import get_db
from app.main import app
from app.models.oauth_identity import OAuthIdentity, OAuthProvider
from app.models.team import Team
from app.models.team_member import TeamMember, TeamRole
from app.models.user import User

FRONTEND = "http://localhost:3000"
COOKIE = "heliox_session"


class FakeRedis:
    def __init__(self):
        self.values = {}

    def ping(self):
        return True

    def incr(self, key):
        self.values[key] = int(self.values.get(key, 0)) + 1
        return self.values[key]

    def expire(self, key, seconds):
        return True

    def exists(self, key):
        return 1 if key in self.values else 0

    def get(self, key):
        return self.values.get(key)

    def getdel(self, key):
        return self.values.pop(key, None)

    def set(self, key, value, ex=None, nx=False, **kwargs):
        self.values[key] = value
        return True

    def setex(self, key, seconds, value):
        self.values[key] = value
        return True

    def delete(self, *keys):
        for key in keys:
            self.values.pop(key, None)

    def ttl(self, key):
        return 60


def _all_settings():
    """Modules keep the settings object from import time and other tests clear the cache: patch all."""
    from app.api.routes import auth_oauth

    objects = [get_settings(), auth_oauth.settings, oauth_google.settings]
    return list({id(obj): obj for obj in objects}.values())


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    for settings in _all_settings():
        monkeypatch.setattr(settings, "FRONTEND_URL", FRONTEND)
        monkeypatch.setattr(settings, "GOOGLE_CLIENT_ID", "fake-google-client")
        monkeypatch.setattr(settings, "GOOGLE_CLIENT_SECRET", "fake-google-secret")
    monkeypatch.setattr(cache, "_redis_client", FakeRedis())


@pytest.fixture
def client(db_session: Session):
    def _get_db():
        yield db_session

    app.dependency_overrides[get_db] = _get_db
    try:
        yield TestClient(app, follow_redirects=False)
    finally:
        app.dependency_overrides.pop(get_db, None)


# ── Fixtures and helpers ───────────────────────────────────────────────────────


def _team(db_session, name="Team", sso=True):
    team = Team(name=f"{name} {uuid4().hex[:6]}", sso_enabled=sso, sso_enforce_domain=False)
    db_session.add(team)
    db_session.commit()
    return team


def _user(db_session, email=None, active=True):
    user = User(
        email=email or f"user-{uuid4().hex[:8]}@example.com",
        full_name="User",
        hashed_password=get_password_hash("Pass-1-word"),
        is_active=active,
    )
    db_session.add(user)
    db_session.commit()
    return user


def _member(db_session, user, team, role=TeamRole.MEMBER):
    db_session.add(TeamMember(team_id=team.id, user_id=user.id, role=role))
    db_session.commit()


def _bind(db_session, user, team, sub):
    identity = OAuthIdentity(
        team_id=team.id,
        user_id=user.id,
        provider=OAuthProvider.GOOGLE,
        provider_user_id=sub,
        email=user.email,
        email_verified=True,
        name="User",
    )
    db_session.add(identity)
    db_session.commit()
    return identity


def _bound_member(db_session, team, sub=None):
    """The normal, legitimate case: an active member of `team` with a Google identity bound to it."""
    user = _user(db_session)
    _member(db_session, user, team)
    return user, _bind(db_session, user, team, sub or f"google-{uuid4().hex[:10]}")


def _start(client, team, redirect_uri=None):
    """
    A real OAuth state for `team`, from the same helper the start route uses, bound
    to `client` the way the start route binds the browser (its transaction cookie).
    A caller's redirect is written into the stored transaction, as the vulnerable
    start route once stored it, so the callback tests prove the callback ignores it.

    The start route itself is covered by test_start_never_stores_the_callers_redirect:
    it compares the UUID column with the request's team ID string, which SQLite's
    UUID binder rejects, and these tests change no SQLAlchemy type behaviour.
    """
    binding = oauth_google.new_browser_binding()
    _, state = oauth_google.build_google_auth_url(
        team_id=str(team.id),
        redirect_uri=get_settings().GOOGLE_REDIRECT_URI,
        binding=binding,
    )
    client.cookies.set(oauth_google.GOOGLE_TX_COOKIE, binding)
    if redirect_uri is not None:
        key = f"google:oauth_state:{state}"
        stored = json.loads(cache._redis_client.values[key])
        cache._redis_client.values[key] = json.dumps({**stored, "frontend_redirect": redirect_uri})
    return state


def _callback(client, state, *, sub, email, verified=True, include_verified=True, exchange_error=None):
    userinfo = {"id": sub, "email": email, "name": "G User", "picture": None}
    if include_verified:
        userinfo["verified_email"] = verified
    with (
        patch("app.api.routes.auth_oauth.exchange_code_for_token", new_callable=AsyncMock) as exchange,
        patch("app.api.routes.auth_oauth.get_google_userinfo", new_callable=AsyncMock) as get_userinfo,
    ):
        exchange.return_value = {"access_token": "fake-access", "refresh_token": "fake-refresh", "expires_in": 3600}
        if exchange_error:
            exchange.side_effect = exchange_error
        get_userinfo.return_value = userinfo
        return client.get(f"/api/v1/auth/google/callback?code=fake&state={state}")


def _sign_in(client, team, *, sub, email, **kwargs):
    return _callback(client, _start(client, team), sub=sub, email=email, **kwargs)


def _snapshot(db_session):
    """
    Everything a sign-in could add or change, to prove a rejection changed nothing.
    Uncommitted work is discarded first: it never persists, and a failed flush would
    otherwise make this query fail. Anything the code actually committed stays visible.
    """
    db_session.rollback()
    db_session.expire_all()
    return {
        "users": sorted(str(u.id) for u in db_session.query(User).all()),
        "memberships": sorted(f"{m.team_id}:{m.user_id}:{m.role}" for m in db_session.query(TeamMember).all()),
        "identities": sorted(
            (
                str(i.id),
                str(i.user_id),
                str(i.team_id),
                i.provider_user_id,
                i.access_token_encrypted,
                str(i.last_login_at),
            )
            for i in db_session.query(OAuthIdentity).all()
        ),
    }


def _assert_rejected(resp, db_session, before, code):
    """A rejection issues no session, changes nothing, and returns to Heliox's login page with a fixed code."""
    assert COOKIE not in resp.cookies, f"VULNERABLE: a session was issued ({resp.headers.get('location')})"
    assert _snapshot(db_session) == before, "VULNERABLE: the rejected sign-in changed users, memberships or identities"
    assert resp.status_code in (302, 303, 307), resp.text[:200]
    location = urlparse(resp.headers["location"])
    assert f"{location.scheme}://{location.netloc}" == FRONTEND, resp.headers["location"]
    assert location.path == "/login", resp.headers["location"]
    assert parse_qs(location.query) == {"error": [code]}, resp.headers["location"]


# ── The legitimate path still works ────────────────────────────────────────────


def test_valid_binding_and_membership_signs_in(client, db_session):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    members_before = _snapshot(db_session)["memberships"]

    resp = _sign_in(client, team, sub=identity.provider_user_id, email=user.email)

    assert resp.status_code == 302 and COOKIE in resp.cookies, resp.headers.get("location")
    assert resp.headers["location"] == f"{FRONTEND}/"
    db_session.refresh(identity)
    assert identity.user_id == user.id and identity.team_id == team.id
    assert identity.last_login_at is not None and identity.access_token_encrypted not in (None, "fake-access")
    assert _snapshot(db_session)["memberships"] == members_before, "a sign-in must not change memberships"
    client.cookies.set(COOKIE, resp.cookies[COOKIE])
    assert client.get("/api/v1/me").json()["team_id"] == str(team.id)


def test_google_reporting_a_new_email_for_a_bound_subject_still_signs_in_the_bound_user(client, db_session):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    users_before = _snapshot(db_session)["users"]
    resp = _sign_in(client, team, sub=identity.provider_user_id, email=f"renamed-{uuid4().hex[:6]}@example.com")
    assert COOKIE in resp.cookies
    assert _snapshot(db_session)["users"] == users_before, "no new account for a changed Google email"
    client.cookies.set(COOKIE, resp.cookies[COOKIE])
    assert client.get("/api/v1/me").json()["team_id"] == str(team.id)


def test_accepted_sign_in_records_the_time_and_a_rejected_one_does_not(client, db_session):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    _sign_in(client, team, sub=identity.provider_user_id, email=user.email, verified=False)
    db_session.refresh(identity)
    assert identity.last_login_at is None
    _sign_in(client, team, sub=identity.provider_user_id, email=user.email)
    db_session.refresh(identity)
    assert isinstance(identity.last_login_at, datetime)


# ── Verification ───────────────────────────────────────────────────────────────


def test_unverified_google_email_is_rejected(client, db_session):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    before = _snapshot(db_session)
    resp = _sign_in(client, team, sub=identity.provider_user_id, email=user.email, verified=False)
    _assert_rejected(resp, db_session, before, "email_not_verified")


def test_missing_verification_field_is_rejected(client, db_session):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    before = _snapshot(db_session)
    resp = _sign_in(client, team, sub=identity.provider_user_id, email=user.email, include_verified=False)
    _assert_rejected(resp, db_session, before, "email_not_verified")


@pytest.mark.parametrize("value", ["true", 1, "yes", None])
def test_verification_must_be_the_boolean_true(client, db_session, value):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    before = _snapshot(db_session)
    resp = _sign_in(client, team, sub=identity.provider_user_id, email=user.email, verified=value)
    _assert_rejected(resp, db_session, before, "email_not_verified")


# ── Bindings, not emails ───────────────────────────────────────────────────────


def test_email_collision_without_a_binding_is_rejected(client, db_session):
    team = _team(db_session)
    existing = _user(db_session)
    _member(db_session, existing, team)  # even a member of this very team needs an established binding
    before = _snapshot(db_session)
    resp = _sign_in(client, team, sub=f"google-{uuid4().hex[:10]}", email=existing.email)
    _assert_rejected(resp, db_session, before, "sso_account_not_linked")


def test_differently_cased_email_collision_is_rejected(client, db_session):
    team = _team(db_session)
    existing = _user(db_session, email=f"case-{uuid4().hex[:6]}@example.com")
    _member(db_session, existing, team)
    before = _snapshot(db_session)
    resp = _sign_in(client, team, sub=f"google-{uuid4().hex[:10]}", email=existing.email.upper())
    _assert_rejected(resp, db_session, before, "sso_account_not_linked")


def test_unknown_google_account_is_not_enrolled(client, db_session):
    # Just-in-time enrollment stays off until an approved invitation/provisioning flow exists
    team = _team(db_session)
    before = _snapshot(db_session)
    resp = _sign_in(client, team, sub=f"google-{uuid4().hex[:10]}", email=f"stranger-{uuid4().hex[:6]}@example.com")
    _assert_rejected(resp, db_session, before, "sso_account_not_linked")


def test_cross_tenant_sign_in_with_a_victims_email_is_rejected(client, db_session):
    victim_team, attacker_team = _team(db_session, "Victim"), _team(db_session, "Attacker")
    victim, _ = _bound_member(db_session, victim_team)
    before = _snapshot(db_session)
    resp = _sign_in(client, attacker_team, sub=f"google-{uuid4().hex[:10]}", email=victim.email)
    _assert_rejected(resp, db_session, before, "sso_account_not_linked")
    assert client.get(f"/api/v1/teams/{victim_team.id}").status_code == 401


def test_identity_bound_to_another_team_is_not_reassigned(client, db_session):
    home, other = _team(db_session, "Home"), _team(db_session, "Other")
    user, identity = _bound_member(db_session, home)
    before = _snapshot(db_session)
    resp = _sign_in(client, other, sub=identity.provider_user_id, email=user.email)
    _assert_rejected(resp, db_session, before, "sso_team_access_denied")
    db_session.refresh(identity)
    assert identity.team_id == home.id and identity.user_id == user.id


def test_unauthorized_self_join_of_an_unrelated_team_is_rejected(client, db_session):
    # A bound user starting the flow for any SSO-enabled team they don't belong to
    home, unrelated = _team(db_session, "Home"), _team(db_session, "Unrelated")
    user, identity = _bound_member(db_session, home)
    before = _snapshot(db_session)
    resp = _sign_in(client, unrelated, sub=identity.provider_user_id, email=user.email)
    _assert_rejected(resp, db_session, before, "sso_team_access_denied")
    assert db_session.query(TeamMember).filter_by(team_id=unrelated.id).count() == 0


def test_removed_member_is_not_re_added(client, db_session):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    db_session.query(TeamMember).filter_by(team_id=team.id, user_id=user.id).delete()
    db_session.commit()
    before = _snapshot(db_session)
    resp = _sign_in(client, team, sub=identity.provider_user_id, email=user.email)
    _assert_rejected(resp, db_session, before, "sso_team_access_denied")
    assert db_session.query(TeamMember).filter_by(team_id=team.id, user_id=user.id).count() == 0


def test_member_of_several_teams_is_rejected(client, db_session):
    # No session can be limited to one team yet, so a Google session would reach every team
    team, second = _team(db_session, "First"), _team(db_session, "Second")
    user, identity = _bound_member(db_session, team)
    _member(db_session, user, second, role=TeamRole.OWNER)
    before = _snapshot(db_session)
    resp = _sign_in(client, team, sub=identity.provider_user_id, email=user.email)
    _assert_rejected(resp, db_session, before, "sso_multi_team_unsupported")
    assert client.get(f"/api/v1/teams/{second.id}").status_code == 401


def test_disabled_user_is_rejected(client, db_session):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    user.is_active = False
    db_session.commit()
    before = _snapshot(db_session)
    resp = _sign_in(client, team, sub=identity.provider_user_id, email=user.email)
    _assert_rejected(resp, db_session, before, "account_disabled")


def test_identity_whose_user_no_longer_exists_is_rejected(client, db_session, monkeypatch):
    # A dangling binding is treated as a conflict, never repaired by email
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    real_get = db_session.get

    def get_without_bound_user(model, ident, *args, **kwargs):
        if model is User and ident == user.id:
            return None
        return real_get(model, ident, *args, **kwargs)

    monkeypatch.setattr(db_session, "get", get_without_bound_user)
    before = _snapshot(db_session)
    resp = _sign_in(client, team, sub=identity.provider_user_id, email=user.email)
    _assert_rejected(resp, db_session, before, "sso_identity_conflict")


def test_identity_helper_never_moves_a_binding_to_another_user_or_team(db_session):
    team, other_team = _team(db_session, "Home"), _team(db_session, "Other")
    owner, identity = _bound_member(db_session, team, sub="google-fixed")
    intruder = _user(db_session)
    for target_user, target_team in ((intruder, team), (owner, other_team)):
        with pytest.raises(Exception):
            oauth_google.upsert_oauth_identity(
                db=db_session,
                team_id=str(target_team.id),
                user=target_user,
                provider_user_id="google-fixed",
                email=target_user.email,
                email_verified=True,
                name=None,
                picture=None,
            )
        db_session.rollback()
        db_session.refresh(identity)
        assert identity.user_id == owner.id and identity.team_id == team.id


# ── Redirects and error details ────────────────────────────────────────────────

MALICIOUS_REDIRECTS = [
    "https://evil.invalid/phish",
    "//evil.invalid/phish",
    "/\\evil.invalid",
    "https:%2F%2Fevil.invalid",
    "%2F%2Fevil.invalid",
    "javascript:alert(1)",
    "http://localhost:3000.evil.invalid",
    "http://localhost:3000@evil.invalid",
]


class _StubTeamSession:
    """Just enough of a Session for the start route's single lookup: query(Team).filter(...).first()."""

    def __init__(self, team):
        self.team = team

    def query(self, model):
        assert model is Team
        return self

    def filter(self, *criteria):
        return self

    def first(self):
        return self.team


@pytest.mark.parametrize("redirect_uri", MALICIOUS_REDIRECTS)
def test_start_never_stores_the_callers_redirect(db_session, redirect_uri):
    from app.api.routes.auth_oauth import OAuthStartRequest, google_oauth_start

    team = _team(db_session)
    result = asyncio.run(
        google_oauth_start(
            db=_StubTeamSession(team),
            request_data=OAuthStartRequest(team_id=str(team.id), redirect_uri=redirect_uri),
            response=Response(),
        )
    )
    stored = json.loads(cache._redis_client.values[f"google:oauth_state:{result['state']}"])
    assert redirect_uri not in repr(stored), f"OPEN REDIRECT: start stored the caller's redirect_uri ({stored})"
    assert stored["team_id"] == str(team.id)


def _callback_with_caller_redirect(client, team, redirect_uri, **kwargs):
    try:
        return _callback(client, _start(client, team, redirect_uri), **kwargs)
    except (httpx.InvalidURL, httpx.RemoteProtocolError) as exc:
        # The client can't even parse the Location: the server echoed the caller's value
        pytest.fail(f"OPEN REDIRECT: the caller's redirect_uri reached the Location header ({exc})")


@pytest.mark.parametrize("redirect_uri", MALICIOUS_REDIRECTS)
def test_success_redirect_ignores_the_callers_redirect(client, db_session, redirect_uri):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    resp = _callback_with_caller_redirect(client, team, redirect_uri, sub=identity.provider_user_id, email=user.email)
    assert COOKIE in resp.cookies
    assert resp.headers["location"] == f"{FRONTEND}/", f"OPEN REDIRECT: {resp.headers['location']}"


@pytest.mark.parametrize("redirect_uri", MALICIOUS_REDIRECTS)
def test_failure_redirect_ignores_the_callers_redirect(client, db_session, redirect_uri):
    team = _team(db_session)
    before = _snapshot(db_session)
    resp = _callback_with_caller_redirect(
        client, team, redirect_uri, sub="google-x", email="x@example.com", exchange_error=RuntimeError("boom")
    )
    assert urlparse(resp.headers["location"]).netloc == "localhost:3000", f"OPEN REDIRECT: {resp.headers['location']}"
    _assert_rejected(resp, db_session, before, "oauth_failed")


def test_exception_details_are_never_disclosed(client, db_session):
    team = _team(db_session)
    secret = "internal detail at /srv/heliox token=ya29.secret"
    resp = _callback(
        client, _start(client, team), sub="google-x", email="x@example.com", exchange_error=RuntimeError(secret)
    )
    location = resp.headers["location"]
    for fragment in ("internal", "srv", "ya29", "secret", "detail"):
        assert fragment not in location, f"RAW ERROR: {location}"
    assert location == f"{FRONTEND}/login?error=oauth_failed"


# ── State, rollback and conflicts ──────────────────────────────────────────────


def test_oauth_state_is_single_use(client, db_session):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    state = _start(client, team)
    first = _callback(client, state, sub=identity.provider_user_id, email=user.email)
    assert COOKIE in first.cookies
    replay_client = TestClient(app, follow_redirects=False)
    before = _snapshot(db_session)
    replay = _callback(replay_client, state, sub=identity.provider_user_id, email=user.email)
    assert COOKIE not in replay.cookies, "VULNERABLE: a used OAuth state signed in again"
    assert replay.status_code == 400
    assert _snapshot(db_session) == before


def test_failure_while_recording_the_sign_in_rolls_back(client, db_session, monkeypatch):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    before = _snapshot(db_session)

    def broken_encryption():
        raise RuntimeError("encryption backend unavailable")

    monkeypatch.setattr(oauth_google, "get_encryption", broken_encryption)
    resp = _sign_in(client, team, sub=identity.provider_user_id, email=user.email)
    _assert_rejected(resp, db_session, before, "oauth_failed")


def test_concurrent_identity_conflict_at_commit_issues_no_session(client, db_session, monkeypatch):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    before = _snapshot(db_session)
    real_commit = db_session.commit

    def conflicting_commit():
        raise IntegrityError("UPDATE oauth_identities", {}, Exception("concurrent update conflict"))

    monkeypatch.setattr(db_session, "commit", conflicting_commit)
    resp = _sign_in(client, team, sub=identity.provider_user_id, email=user.email)
    monkeypatch.setattr(db_session, "commit", real_commit)
    _assert_rejected(resp, db_session, before, "oauth_failed")


def test_domain_restriction_still_applies_to_a_bound_member(client, db_session):
    team = _team(db_session)
    user, identity = _bound_member(db_session, team)
    before = _snapshot(db_session)  # expires loaded objects, so it must come first
    # Set on the loaded object: SQLite can't store the Postgres ARRAY column
    set_committed_value(team, "sso_enforce_domain", True)
    set_committed_value(team, "allowed_email_domains", ["allowed.example"])
    resp = _sign_in(client, team, sub=identity.provider_user_id, email=user.email)
    _assert_rejected(resp, db_session, before, "domain_not_allowed")
