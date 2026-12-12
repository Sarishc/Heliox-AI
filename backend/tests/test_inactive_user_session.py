"""HLX-021: a deactivated user's still-valid session must not reach team data.

Login refuses inactive users, but a session token issued before deactivation
stays valid until it expires. Every session team-resolution path must check
User.is_active, or a removed employee keeps reading their team's spend.
"""

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.api.routes.events import _resolve_team_id
from app.auth.deps import get_current_user_optional
from app.auth.security import create_access_token, get_password_hash
from app.auth.team_resolution import (
    get_team_api_key_or_session_optional,
    verify_team_api_key_or_session,
)
from app.core.db import get_db
from app.main import app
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


def _member(db_session: Session, *, active: bool) -> tuple[User, str]:
    team = Team(name=f"Team {'on' if active else 'off'}")
    user = User(
        email=f"member-{'on' if active else 'off'}@example.com",
        hashed_password=get_password_hash("correct horse battery staple"),
        is_active=active,
    )
    db_session.add_all([team, user])
    db_session.flush()
    db_session.add(TeamMember(team_id=team.id, user_id=user.id, role=TeamRole.OWNER))
    db_session.commit()
    return user, create_access_token({"sub": user.email})


def _request(token: str) -> Request:
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [(b"authorization", f"Bearer {token}".encode())],
            "query_string": b"",
        }
    )


def test_inactive_session_gets_401_on_team_endpoint(client: TestClient, db_session: Session):
    _, token = _member(db_session, active=False)
    response = client.get("/api/v1/budgets", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


def test_active_session_still_reaches_team_endpoint(client: TestClient, db_session: Session):
    _, token = _member(db_session, active=True)
    response = client.get("/api/v1/budgets", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200


async def test_required_resolution_refuses_inactive_user(db_session: Session):
    _, token = _member(db_session, active=False)
    with pytest.raises(HTTPException) as exc:
        await verify_team_api_key_or_session(_request(token), db_session)
    assert exc.value.status_code == 401


async def test_optional_resolution_ignores_inactive_user(db_session: Session, monkeypatch):
    from app.core.config import get_settings

    # In dev the optional resolver returns None for "no valid identity"; in production it raises 401.
    monkeypatch.setattr(get_settings(), "ENV", "dev")
    _, token = _member(db_session, active=False)
    assert await get_team_api_key_or_session_optional(_request(token), db_session) is None


async def test_optional_resolution_refuses_inactive_user_in_production(db_session: Session, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "ENV", "production")
    _, token = _member(db_session, active=False)
    with pytest.raises(HTTPException) as exc:
        await get_team_api_key_or_session_optional(_request(token), db_session)
    assert exc.value.status_code == 401


async def test_optional_resolution_keeps_active_user(db_session: Session):
    user, token = _member(db_session, active=True)
    ctx = await get_team_api_key_or_session_optional(_request(token), db_session)
    assert ctx is not None


async def test_event_stream_refuses_inactive_user(db_session: Session):
    _, token = _member(db_session, active=False)
    with pytest.raises(HTTPException) as exc:
        await _resolve_team_id(_request(token), db_session)
    assert exc.value.status_code == 401


async def test_optional_current_user_is_none_for_inactive_user(db_session: Session):
    _, token = _member(db_session, active=False)
    assert await get_current_user_optional(_request(token), db_session, None) is None


async def test_optional_current_user_returns_active_user(db_session: Session):
    user, token = _member(db_session, active=True)
    found = await get_current_user_optional(_request(token), db_session, None)
    assert found is not None and found.id == user.id
