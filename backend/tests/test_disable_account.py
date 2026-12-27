"""A platform admin can disable an account, which ends its sessions for good, and enable it again."""

import pytest
from fastapi.testclient import TestClient
from redis.exceptions import RedisError

from app.auth import sessions
from app.auth.security import get_password_hash
from app.core.config import get_settings
from app.core.db import get_db
from app.main import app
from app.models.audit_log import AuditLog
from app.models.team import Team
from app.models.team_api_key import TeamAPIKey
from app.models.team_member import TeamMember, TeamRole
from app.models.user import User

PASSWORD = "correct horse battery staple"
ADMIN_KEY = "admin-key-for-this-test"
DISABLE, ENABLE = "/api/v1/admin/accounts/disable", "/api/v1/admin/accounts/enable"


@pytest.fixture
def client(db_session, monkeypatch):
    monkeypatch.setattr(get_settings(), "ADMIN_API_KEY", ADMIN_KEY)
    app.dependency_overrides[get_db] = lambda: db_session
    yield TestClient(app)
    app.dependency_overrides.pop(get_db, None)


@pytest.fixture
def person(db_session):
    team = Team(name="Compromised Co")
    user = User(email="person@example.com", hashed_password=get_password_hash(PASSWORD))
    other = User(email="colleague@example.com", hashed_password=get_password_hash(PASSWORD))
    db_session.add_all([team, user, other])
    db_session.flush()
    db_session.add_all(TeamMember(team_id=team.id, user_id=u.id, role=TeamRole.OWNER) for u in (user, other))
    for name, active in (("in use", True), ("revoked", False)):
        db_session.add(
            TeamAPIKey(
                team_id=team.id,
                key_name=name,
                key_hash=TeamAPIKey.hash_key(name),
                is_active=active,
                created_by_user_id=user.id,
            )
        )
    db_session.commit()
    return user, other


def ask(client, path, email="person@example.com", **more):
    return client.post(path, json={"email": email, **more}, headers={"X-API-Key": ADMIN_KEY})


def works(client, token):
    return client.get("/api/v1/budgets", headers={"Authorization": f"Bearer {token}"}).status_code == 200


def signs_in(client, password=PASSWORD):
    fresh = TestClient(app)
    answer = fresh.post("/api/v1/auth/login", data={"username": "person@example.com", "password": password})
    return answer.status_code == 200


def test_disabling_ends_every_session_and_they_stay_ended_after_enabling(client, person):
    user, other = person
    stolen, second, colleague = (sessions.open_session(u) for u in (user, user, other))
    assert works(client, stolen)

    answer = ask(client, DISABLE)
    assert answer.status_code == 200, answer.text
    assert answer.json()["is_active"] is False
    assert answer.json()["sessions_ended"] == 2
    assert [key["key_name"] for key in answer.json()["active_keys_created"]] == ["in use"]
    assert not works(client, stolen)
    assert not signs_in(client)
    assert works(client, colleague)

    assert ask(client, ENABLE).json()["is_active"] is True
    assert signs_in(client)
    assert not works(client, stolen) and not works(client, second)


def test_a_leaked_password_can_be_cancelled_when_enabling(client, person):
    ask(client, DISABLE)
    assert ask(client, ENABLE, cancel_password=True).status_code == 200
    assert not signs_in(client)


def test_each_change_is_in_the_activity_log_once(client, person, db_session):
    for path in (DISABLE, DISABLE, ENABLE, ENABLE):
        assert ask(client, path).status_code == 200
    actions = [log.action for log in db_session.query(AuditLog).order_by(AuditLog.created_at)]
    assert sorted(actions) == ["account_disabled", "account_enabled"]


def test_only_a_platform_admin_can_do_it_and_not_to_themselves(client, person, db_session):
    user, _ = person
    token = sessions.open_session(user)
    signed_in = {"Authorization": f"Bearer {token}"}
    for path in (DISABLE, ENABLE):
        assert client.post(path, json={"email": "colleague@example.com"}, headers=signed_in).status_code == 403
        assert client.post(path, json={"email": "colleague@example.com"}).status_code == 403
    user.is_platform_admin = True
    db_session.commit()
    assert client.post(DISABLE, json={"email": user.email}, headers=signed_in).status_code == 400
    assert works(client, token)


def test_an_unknown_email_is_named_as_such(client):
    assert ask(client, DISABLE, email="nobody@example.com").status_code == 404


def test_the_admin_hears_when_sessions_could_not_be_ended(client, person, db_session, monkeypatch):
    class Down:
        def scan_iter(self, **_):
            raise RedisError("down")

    monkeypatch.setattr(sessions, "require_redis", Down)
    answer = ask(client, DISABLE)
    assert answer.status_code == 503
    assert "Send the request again" in answer.text
    db_session.refresh(person[0])
    assert person[0].is_active is False
