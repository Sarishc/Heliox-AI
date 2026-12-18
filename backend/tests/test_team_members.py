"""HLX-053: owners and admins list and remove team members; viewers cannot.

Only an owner grants, changes or removes the owner role, and a team always keeps an owner.
"""

from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.auth.security import create_access_token, get_password_hash
from app.core.db import get_db
from app.main import app
from app.models.audit_log import AuditLog
from app.models.team import Team
from app.models.team_member import TeamMember, TeamRole
from app.models.user import User


@pytest.fixture
def client(db_session: Session):
    def _get_db():
        yield db_session

    app.dependency_overrides[get_db] = _get_db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.fixture
def team(db_session: Session):
    """Team A with an owner, an admin and a viewer; team B has its own owner."""
    team_a, team_b = Team(name="Team A"), Team(name="Team B")
    db_session.add_all([team_a, team_b])
    db_session.flush()
    people = {}
    for name, team_obj, role in (
        ("owner", team_a, TeamRole.OWNER),
        ("admin", team_a, TeamRole.ADMIN),
        ("viewer", team_a, TeamRole.VIEWER),
        ("other", team_b, TeamRole.OWNER),
    ):
        user = User(email=f"{name}@example.com", hashed_password=get_password_hash("x" * 12), is_active=True)
        db_session.add(user)
        db_session.flush()
        member = TeamMember(team_id=team_obj.id, user_id=user.id, role=role)
        db_session.add(member)
        db_session.flush()
        token = create_access_token({"sub": user.email})
        people[name] = {
            "member_id": str(member.id),
            "user_id": str(user.id),
            "auth": {"Authorization": f"Bearer {token}", "X-Team-Id": str(team_obj.id)},
        }
    db_session.commit()
    return str(team_a.id), people


def _members(db_session, team_id):
    db_session.expire_all()
    return {m.user.email: m.role for m in db_session.query(TeamMember).filter(TeamMember.team_id == UUID(team_id))}


def test_owner_and_admin_list_members_with_emails_and_roles(client, team):
    team_id, p = team
    for who in ("owner", "admin"):
        listed = client.get(f"/api/v1/teams/{team_id}/members", headers=p[who]["auth"])
        assert listed.status_code == 200, listed.text
        assert {(m["email"], m["role"]) for m in listed.json()} == {
            ("owner@example.com", "owner"),
            ("admin@example.com", "admin"),
            ("viewer@example.com", "viewer"),
        }


def test_viewers_and_other_teams_cannot_list(client, team):
    team_id, p = team
    assert client.get(f"/api/v1/teams/{team_id}/members", headers=p["viewer"]["auth"]).status_code == 403
    assert client.get(f"/api/v1/teams/{team_id}/members", headers=p["other"]["auth"]).status_code == 403


def test_owner_removes_a_viewer_who_then_loses_access(client, db_session, team):
    team_id, p = team
    removed = client.delete(f"/api/v1/teams/{team_id}/members/{p['viewer']['member_id']}", headers=p["owner"]["auth"])
    assert removed.status_code == 204, removed.text
    assert "viewer@example.com" not in _members(db_session, team_id)
    assert db_session.query(AuditLog).filter_by(team_id=UUID(team_id), action="member_removed").count() == 1
    assert client.get("/api/v1/costs/", headers=p["viewer"]["auth"]).status_code in (401, 403)


def test_a_viewer_cannot_remove_anyone(client, db_session, team):
    team_id, p = team
    gone = client.delete(f"/api/v1/teams/{team_id}/members/{p['admin']['member_id']}", headers=p["viewer"]["auth"])
    assert gone.status_code == 403
    assert "admin@example.com" in _members(db_session, team_id)


def test_a_member_of_another_team_is_not_found(client, team):
    team_id, p = team
    gone = client.delete(f"/api/v1/teams/{team_id}/members/{p['other']['member_id']}", headers=p["owner"]["auth"])
    assert gone.status_code == 404


def test_an_admin_cannot_touch_the_owner_role(client, db_session, team):
    team_id, p = team
    admin = p["admin"]["auth"]
    owner_path = f"/api/v1/teams/{team_id}/members/{p['owner']['member_id']}"
    assert client.delete(owner_path, headers=admin).status_code == 403
    assert client.put(owner_path, json={"role": "viewer"}, headers=admin).status_code == 403
    promote_self = client.put(
        f"/api/v1/teams/{team_id}/members/{p['admin']['member_id']}", json={"role": "owner"}, headers=admin
    )
    assert promote_self.status_code == 403
    assert _members(db_session, team_id) == {
        "owner@example.com": TeamRole.OWNER,
        "admin@example.com": TeamRole.ADMIN,
        "viewer@example.com": TeamRole.VIEWER,
    }


def test_the_last_owner_cannot_leave_or_step_down(client, db_session, team):
    team_id, p = team
    owner = p["owner"]["auth"]
    owner_path = f"/api/v1/teams/{team_id}/members/{p['owner']['member_id']}"
    assert client.delete(owner_path, headers=owner).status_code == 409
    assert client.put(owner_path, json={"role": "admin"}, headers=owner).status_code == 409

    # With a second owner, the first may step down.
    promoted = client.put(
        f"/api/v1/teams/{team_id}/members/{p['admin']['member_id']}", json={"role": "owner"}, headers=owner
    )
    assert promoted.status_code == 200, promoted.text
    assert client.delete(owner_path, headers=owner).status_code == 204
    assert _members(db_session, team_id)["admin@example.com"] == TeamRole.OWNER


def test_an_admin_may_manage_other_admins_and_viewers(client, db_session, team):
    """Admins manage non-owner roles; only the owner role is reserved to owners."""
    team_id, p = team
    admin = p["admin"]["auth"]
    demoted = client.put(
        f"/api/v1/teams/{team_id}/members/{p['viewer']['member_id']}", json={"role": "admin"}, headers=admin
    )
    assert demoted.status_code == 200, demoted.text
    assert client.delete(f"/api/v1/teams/{team_id}/members/{p['admin']['member_id']}", headers=admin).status_code == 204
    assert _members(db_session, team_id) == {"owner@example.com": TeamRole.OWNER, "viewer@example.com": TeamRole.ADMIN}


def test_nobody_is_added_to_a_team_without_accepting_an_invite(client, db_session, team):
    """HLX-097: knowing someone's user id is not enough, even for the owner."""
    team_id, p = team
    before = _members(db_session, team_id)

    added = client.post(
        f"/api/v1/teams/{team_id}/members",
        json={"team_id": team_id, "user_id": p["other"]["user_id"], "role": "viewer"},
        headers=p["owner"]["auth"],
    )

    assert added.status_code == 405
    assert _members(db_session, team_id) == before


def _invite(client, team_id, who, email, role):
    return client.post(f"/api/v1/teams/{team_id}/invites", json={"email": email, "role": role}, headers=who["auth"])


def test_an_existing_user_joins_by_accepting_an_invite(client, db_session, team):
    team_id, p = team
    invite = _invite(client, team_id, p["admin"], "other@example.com", "viewer")
    assert invite.status_code == 201, invite.text
    assert "other@example.com" not in _members(db_session, team_id)
    token = invite.json()["invite_link"].rsplit("/", 1)[1]

    not_them = client.post(
        f"/api/v1/invite/{token}/accept", json={"email": "other@example.com"}, headers=p["viewer"]["auth"]
    )
    assert not_them.status_code == 400
    accepted = client.post(
        f"/api/v1/invite/{token}/accept", json={"email": "other@example.com"}, headers=p["other"]["auth"]
    )

    assert accepted.status_code == 200, accepted.text
    assert _members(db_session, team_id)["other@example.com"] == TeamRole.VIEWER


def test_only_an_owner_can_invite_an_owner(client, db_session, team):
    """Otherwise an admin could make themselves owner by inviting a second address of their own."""
    team_id, p = team
    refused = _invite(client, team_id, p["admin"], "admin+second@example.com", "owner")
    assert refused.status_code == 403
    assert "owner" in refused.json()["message"].lower()
    assert _invite(client, team_id, p["admin"], "colleague@example.com", "admin").status_code == 201
    assert _invite(client, team_id, p["owner"], "cofounder@example.com", "owner").status_code == 201
