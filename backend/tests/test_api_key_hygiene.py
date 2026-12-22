"""HLX-023 / HLX-109: keys belong to the team. They outlive their creator, but not unnoticed."""

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.models.team_api_key import TeamAPIKey
from app.models.team_member import TeamMember, TeamRole
from app.models.user import User
from app.services import api_keys


@pytest.fixture
def team(pg_api, monkeypatch):
    """An owner, and an admin who joined the owner's team."""
    monkeypatch.setattr("app.api.routes.teams.check_team_limit", lambda *args: None)  # one key on the free plan
    owner, admin = pg_api.signed_in("owner"), pg_api.signed_in("admin")
    with pg_api.session() as db:
        user_id = db.query(User.id).filter(User.email == admin.email).scalar()
        member = TeamMember(team_id=uuid.UUID(owner.team_id), user_id=user_id, role=TeamRole.ADMIN)
        db.add(member)
        db.commit()
        owner.admin_membership = str(member.id)
    owner.url = f"/api/v1/teams/{owner.team_id}"
    return owner, admin


def _create(client, team, **extra):
    body = {"team_id": team.team_id, "key_name": "pipeline", "scope": "ingest", **extra}
    created = client.post(f"{team.url}/api-keys", json=body)
    assert created.status_code == 200, created.text
    return created.json()


def _listed(team, key_id):
    return next(key for key in team.get(f"{team.url}/api-keys").json() if key["id"] == key_id)


def _ingest(pg_api, secret):
    row = {"date": "2026-12-01", "provider": "aws", "gpu_type": "a100", "cost_usd": 5}
    return (
        pg_api.anonymous()
        .post("/api/v1/ingest/cost", json={"records": [row]}, headers={"X-API-Key": secret})
        .status_code
    )


def test_a_removed_members_key_works_on_and_is_flagged(pg_api, team):
    owner, admin = team
    theirs, ours = _create(admin, owner), _create(owner, owner)
    assert _listed(owner, theirs["id"])["created_by"] == admin.email
    assert _listed(owner, theirs["id"])["creator_left"] is False

    assert owner.delete(f"{owner.url}/members/{owner.admin_membership}").status_code == 204
    assert _listed(owner, theirs["id"])["creator_left"] is True
    assert _listed(owner, ours["id"])["creator_left"] is False
    assert _ingest(pg_api, theirs["api_key"]) == 200

    # Rotating makes it the owner's key, and the one the member knew stops working
    rotated = owner.post(
        f"{owner.url}/api-keys/{theirs['id']}/rotate", json={"team_id": owner.team_id, "key_name": "pipeline"}
    ).json()
    listed = _listed(owner, rotated["id"])
    assert listed["creator_left"] is False and listed["created_by"] == owner.email
    assert _ingest(pg_api, theirs["api_key"]) == 401 and _ingest(pg_api, rotated["api_key"]) == 200


def test_a_disabled_persons_key_is_flagged(pg_api, team):
    owner, admin = team
    key = _create(admin, owner)
    with pg_api.session() as db:
        db.query(User).filter(User.email == admin.email).update({"is_active": False})
        db.commit()
    assert _listed(owner, key["id"])["creator_left"] is True


def test_last_use_is_shown_in_utc(pg_api, team):
    owner, _ = team
    key = _create(owner, owner)
    assert _listed(owner, key["id"])["last_used_at"] is None
    before = datetime.now(timezone.utc)
    _ingest(pg_api, key["api_key"])
    used = datetime.fromisoformat(_listed(owner, key["id"])["last_used_at"])
    assert before - timedelta(seconds=1) <= used <= datetime.now(timezone.utc)


def test_a_key_can_expire_and_rotating_keeps_its_lifetime_and_scope(pg_api, team):
    owner, _ = team
    key = _create(owner, owner, expires_in_days=30)
    expires = datetime.fromisoformat(key["expires_at"])
    assert timedelta(days=29, hours=23) < expires - datetime.now(timezone.utc) <= timedelta(days=30)
    with pg_api.session() as db:  # an exact 30-day lifetime
        db.query(TeamAPIKey).filter(TeamAPIKey.id == uuid.UUID(key["id"])).update(
            {"created_at": expires - timedelta(days=30), "expires_at": expires}
        )
        db.commit()
    body = {"team_id": owner.team_id, "key_name": "pipeline", "scope": "full"}
    url = f"{owner.url}/api-keys/{key['id']}/rotate"
    rotated = owner.post(url, json=body).json()
    lasts = datetime.fromisoformat(rotated["expires_at"]) - datetime.now(timezone.utc)
    assert timedelta(days=29, hours=23) < lasts <= timedelta(days=30, seconds=5) and rotated["scope"] == "ingest"
    assert owner.post(url, json=body).status_code == 409  # revoked keys stay revoked
    assert "expires_at" in _create(owner, owner) and _create(owner, owner)["expires_at"] is None


def test_the_platform_admins_rotation_keeps_the_scope(db_session):
    from app.models.team import Team

    team = Team(name="Scoped")
    db_session.add(team)
    db_session.commit()
    key = TeamAPIKey(team_id=team.id, key_name="agent", key_hash="h", is_active=True, scope="ingest")
    db_session.add(key)
    db_session.commit()
    replacement, _ = api_keys.rotate(key, "agent 2", None)
    assert (replacement.scope, replacement.expires_at, key.is_active) == ("ingest", None, False)


def test_the_team_is_reminded_once_a_week_ahead(pg_api, team, monkeypatch):
    owner, _ = team
    soon, later = _create(owner, owner, expires_in_days=30), _create(owner, owner, expires_in_days=90)
    revoked = _create(owner, owner, expires_in_days=30)
    owner.delete(f"{owner.url}/api-keys/{revoked['id']}")
    sent, arrives = [], False

    async def deliver(db, team_id, subject, lines):
        if str(team_id) == owner.team_id:
            sent.append(subject)
        return arrives

    monkeypatch.setattr("app.services.integration_health._deliver", deliver)

    def run(days):
        with pg_api.session() as db:
            asyncio.run(api_keys.remind_of_expiring_keys(db, datetime.now(timezone.utc) + timedelta(days=days)))
        return len(sent)

    assert run(20) == 0
    assert run(24) == 1  # not delivered, so tried again
    arrives = True
    assert run(25) == 2
    assert run(26) == 2
    assert "pipeline" in sent[0] and later["id"] != soon["id"]
