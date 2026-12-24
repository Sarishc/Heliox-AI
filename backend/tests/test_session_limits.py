"""
HLX-019 and HLX-020: people stay signed in while active, are signed out after an idle hour, sign in again
12 hours after signing in, and lose every session when their password is reset.
"""

import time
from types import SimpleNamespace

import jwt
import pytest
from fastapi.testclient import TestClient

from app.api.routes import events as events_route
from app.auth import sessions
from app.auth.security import get_password_hash
from app.core.cache import require_redis
from app.core.config import get_settings
from app.core.db import get_db
from app.crud import user as crud_user
from app.main import app
from app.models.team import Team
from app.models.team_member import TeamMember, TeamRole
from app.models.user import User

ACTIVITY = "/api/v1/auth/activity"
COOKIE = get_settings().AUTH_COOKIE_NAME
PASSWORD = "correct horse battery staple"
MINUTE, HOUR = 60, 3600


@pytest.fixture
def client(db_session):
    app.dependency_overrides[get_db] = lambda: db_session
    yield TestClient(app)
    app.dependency_overrides.pop(get_db, None)


@pytest.fixture
def user(db_session):
    team = Team(name="Session team")
    user = User(email="session@example.com", hashed_password=get_password_hash(PASSWORD), is_active=True)
    db_session.add_all([team, user])
    db_session.flush()
    db_session.add(TeamMember(team_id=team.id, user_id=user.id, role=TeamRole.OWNER))
    db_session.commit()
    return user


def _bearer(token):
    return {"Authorization": f"Bearer {token}"}


def _works(client, token):
    codes = {
        client.get(path, headers=_bearer(token)).status_code
        for path in ("/api/v1/me", "/api/v1/teams/", "/api/v1/anomalies", "/api/v1/events/recent")
    }
    assert codes in ({200}, {401}), codes
    return codes == {200}


def _key(token):
    return "heliox:session:" + jwt.decode(token, options={"verify_signature": False})["sid"]


def _pass(token, seconds):
    """Let idle time pass: Redis counts down the session's key."""
    left = require_redis().ttl(_key(token)) - seconds
    require_redis().expire(_key(token), left)  # zero or less deletes it, as expiry does


def _opened_ago(monkeypatch, user, seconds):
    with monkeypatch.context() as patch:
        patch.setattr(sessions, "time", SimpleNamespace(time=lambda: time.time() - seconds))
        return sessions.open_session(user)


def test_an_active_person_stays_signed_in_past_30_minutes(client, user):
    token = sessions.open_session(user)
    for _ in range(4):
        _pass(token, 40 * MINUTE)
        assert _works(client, token)
        assert client.post(ACTIVITY, headers=_bearer(token)).status_code == 204


def test_an_idle_hour_signs_out(client, user):
    token = sessions.open_session(user)
    _pass(token, 59 * MINUTE)
    assert _works(client, token)
    _pass(token, MINUTE)
    assert not _works(client, token)
    # and activity cannot bring it back
    assert client.post(ACTIVITY, headers=_bearer(token)).status_code == 401
    assert not _works(client, token)


def test_other_requests_do_not_count_as_activity(client, user):
    token = sessions.open_session(user)
    _pass(token, 30 * MINUTE)
    before = require_redis().ttl(_key(token))
    assert _works(client, token)
    assert client.post("/api/v1/auth/set-session", json={"token": token}).status_code == 200
    assert require_redis().ttl(_key(token)) <= before


def test_twelve_hours_after_sign_in_activity_no_longer_helps(client, user, monkeypatch):
    token = _opened_ago(monkeypatch, user, 12 * HOUR - MINUTE)
    expiry = jwt.decode(token, options={"verify_signature": False})["exp"]
    assert client.post(ACTIVITY, headers=_bearer(token)).status_code == 204
    moved = client.post("/api/v1/auth/set-session", json={"token": token}).cookies[COOKIE]
    assert jwt.decode(moved, options={"verify_signature": False})["exp"] == expiry
    client.cookies.clear()

    old = _opened_ago(monkeypatch, user, 12 * HOUR)
    assert require_redis().ttl(_key(old)) > 0  # still within the idle hour
    assert not _works(client, old)
    assert client.post(ACTIVITY, headers=_bearer(old)).status_code == 401
    assert client.post("/api/v1/auth/set-session", json={"token": old}).status_code == 401


def test_signing_out_ends_every_copy(client, user):
    token, elsewhere = sessions.open_session(user), sessions.open_session(user)
    copy = client.post("/api/v1/auth/set-session", json={"token": token}).cookies[COOKIE]
    assert client.post("/api/v1/auth/logout").status_code == 200
    client.cookies.clear()
    for ended in (token, copy):
        assert not _works(client, ended)
        assert client.post(ACTIVITY, headers=_bearer(ended)).status_code == 401
        assert client.post("/api/v1/auth/set-session", json={"token": ended}).status_code == 401
    assert _works(client, elsewhere)  # another device's session is its own


def test_a_password_reset_ends_every_session(client, user, db_session):
    devices = [sessions.open_session(user) for _ in range(3)]
    link = crud_user.create_password_reset_token(db_session, user=user)
    assert all(_works(client, token) for token in devices)
    reset = client.post("/api/v1/auth/reset-password", json={"token": link, "new_password": "a new long password"})
    assert reset.status_code == 200
    for token in devices:
        assert not _works(client, token)
        assert client.post(ACTIVITY, headers=_bearer(token)).status_code == 401
        assert client.post("/api/v1/auth/set-session", json={"token": token}).status_code == 401
    assert _works(client, sessions.open_session(user))


def test_a_disabled_account_cannot_stay_signed_in(client, user, db_session):
    token = sessions.open_session(user)
    user.is_active = False
    db_session.commit()
    assert not _works(client, token)
    assert client.post(ACTIVITY, headers=_bearer(token)).status_code == 401


def test_a_one_team_session_ends_with_its_teams_membership_only(client, user, db_session):
    member = db_session.query(TeamMember).filter_by(user_id=user.id).one()
    token = sessions.open_session(user, only_team=member.team_id)
    assert client.post(ACTIVITY, headers=_bearer(token)).status_code == 204
    other = Team(name="Another team")
    db_session.add(other)
    db_session.flush()
    db_session.add(TeamMember(team_id=other.id, user_id=user.id, role=TeamRole.VIEWER))
    db_session.commit()
    assert client.post(ACTIVITY, headers=_bearer(token)).status_code == 204  # joining another team changes nothing
    db_session.query(TeamMember).filter_by(user_id=user.id, team_id=member.team_id).delete()
    db_session.commit()
    assert client.post(ACTIVITY, headers=_bearer(token)).status_code == 401


def test_me_needs_a_session_but_not_a_team(client, user, db_session):
    """The web app uses it to tell a signed-out person (401) from one without a team yet."""
    assert client.get("/api/v1/me").status_code == 401
    db_session.query(TeamMember).filter_by(user_id=user.id).delete()
    db_session.commit()
    me = client.get("/api/v1/me", headers=_bearer(sessions.open_session(user)))
    assert me.status_code == 200 and me.json()["team_id"] == ""


def test_password_and_invite_sign_in_open_the_same_kind_of_session(client, user, db_session):
    from datetime import datetime, timedelta, timezone

    from app.models.team_invite import TeamInvite, hash_invite_token

    login = client.post("/api/v1/auth/login", data={"username": user.email, "password": PASSWORD})
    client.cookies.clear()
    team_id = db_session.query(TeamMember).filter_by(user_id=user.id).one().team_id
    expires = datetime.now(timezone.utc) + timedelta(days=1)
    invited = "invited@example.com"
    db_session.add(
        TeamInvite(team_id=team_id, email=invited, role="viewer", token_hash=hash_invite_token("i"), expires_at=expires)
    )
    db_session.commit()
    accept = client.post("/api/v1/invite/i/accept", json={"email": invited, "password": PASSWORD})
    for response in (login, accept):
        assert response.status_code == 200, response.text
        assert f"Max-Age={12 * HOUR}" in response.headers["set-cookie"]
        token = response.cookies[COOKIE]
        left = jwt.decode(token, options={"verify_signature": False})["exp"] - time.time()
        assert 12 * HOUR - MINUTE < left <= 12 * HOUR
        assert HOUR - MINUTE < require_redis().ttl(_key(token)) <= HOUR


def test_only_the_sessions_module_issues_session_tokens():
    """One rule for every sign-in path: a new path cannot bring its own lifetime."""
    from pathlib import Path

    source = Path(sessions.__file__).resolve().parents[1]
    for needle in ("jwt.encode(", "key=settings.AUTH_COOKIE_NAME,\n        value="):
        users = [p.name for p in source.rglob("*.py") if needle in p.read_text()]
        assert users == ["sessions.py"], needle


@pytest.mark.parametrize("ending", ["idle", "sign-out", "reset", "disabled", "left the team"])
def test_an_open_stream_ends_with_its_session(client, user, db_session, monkeypatch, ending):
    token = sessions.open_session(user)
    team_id = db_session.query(TeamMember).filter_by(user_id=user.id).one().team_id
    monkeypatch.setattr(events_route, "PING_INTERVAL_SECONDS", 0)
    monkeypatch.setattr(events_route, "SessionLocal", lambda: SimpleNamespace(query=db_session.query, close=lambda: 0))
    monkeypatch.setattr(events_route, "acquire_conn_slot", lambda *a: True)
    monkeypatch.setattr(events_route, "release_conn_slot", lambda *a: None)

    async def events(team, queue, stop_event):
        yield events_route._open_line()
        yield events_route._sse_line("sync.completed", "before", "1")
        if ending == "idle":
            _pass(token, HOUR)
        elif ending == "sign-out":
            sessions.close_session(token)
        elif ending == "reset":
            crud_user.reset_password(db_session, user=user, new_password="a new long password")
        elif ending == "disabled":
            user.is_active = False
            db_session.commit()
        else:
            db_session.query(TeamMember).filter_by(user_id=user.id, team_id=team_id).delete()
            db_session.commit()
        yield events_route._sse_line("sync.completed", "after", "2")
        raise AssertionError("the stream went on")

    async def quiet(channel, queue, stop_event):
        await stop_event.wait()

    monkeypatch.setattr(events_route, "_sse_generator", events)
    monkeypatch.setattr(events_route, "_redis_subscriber", quiet)
    before = require_redis().ttl(_key(token))
    body = client.get("/api/v1/events/stream", headers=_bearer(token)).text
    assert "before" in body and "after" not in body
    assert require_redis().ttl(_key(token)) <= before  # the stream itself is not activity
