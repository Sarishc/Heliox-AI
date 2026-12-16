"""HLX-022: a user in several teams acts on exactly one team per request.

X-Team-Id picks one of the user's own teams; any other team is refused. Without
the header the user gets the team they joined first, every time.
"""

from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.auth.security import create_access_token, get_password_hash
from app.core.db import get_db
from app.main import app
from app.models.cost import CostSnapshot
from app.models.team import Team
from app.models.team_member import TeamMember, TeamRole
from app.models.user import User


@pytest.fixture
def client(db_session: Session):
    def _get_db():
        yield db_session

    app.dependency_overrides[get_db] = _get_db
    try:
        yield TestClient(app, raise_server_exceptions=False)
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.fixture
def two_teams(db_session: Session):
    """A user who owns team A (joined first) and is a viewer of team B; team C is someone else's."""
    teams = {name: Team(name=f"Team {name}") for name in "ABC"}
    user = User(email="two-teams@example.com", hashed_password=get_password_hash("x" * 16), is_active=True)
    db_session.add_all([*teams.values(), user])
    db_session.flush()
    joined = datetime(2026, 1, 1, tzinfo=timezone.utc)
    # B's row is inserted first, so the default cannot come from insertion order.
    db_session.add(
        TeamMember(team_id=teams["B"].id, user_id=user.id, role=TeamRole.VIEWER, created_at=joined + timedelta(days=1))
    )
    db_session.add(TeamMember(team_id=teams["A"].id, user_id=user.id, role=TeamRole.OWNER, created_at=joined))
    for name, team in teams.items():
        db_session.add(
            CostSnapshot(team_id=team.id, date=date(2026, 12, 1), provider="aws", gpu_type=f"gpu-{name}", cost_usd=1)
        )
    db_session.commit()
    headers = {"Authorization": f"Bearer {create_access_token({'sub': user.email})}"}
    return {name: str(team.id) for name, team in teams.items()}, headers


def _gpu_types(response):
    assert response.status_code == 200, response.text
    return {row["gpu_type"] for row in response.json()}


def test_without_a_header_the_first_joined_team_is_used(client, two_teams):
    ids, auth = two_teams
    me = client.get("/api/v1/me", headers=auth).json()
    assert (me["team_id"], me["role"]) == (ids["A"], "owner")
    assert _gpu_types(client.get("/api/v1/costs/", headers=auth)) == {"gpu-A"}


def test_x_team_id_selects_the_other_team_and_only_that_team(client, two_teams):
    ids, auth = two_teams
    headers = {**auth, "X-Team-Id": ids["B"]}
    me = client.get("/api/v1/me", headers=headers).json()
    assert (me["team_id"], me["role"]) == (ids["B"], "viewer")
    assert _gpu_types(client.get("/api/v1/costs/", headers=headers)) == {"gpu-B"}


def test_a_team_the_user_does_not_belong_to_is_refused(client, two_teams):
    ids, auth = two_teams
    headers = {**auth, "X-Team-Id": ids["C"]}
    assert client.get("/api/v1/costs/", headers=headers).status_code == 403
    assert client.get("/api/v1/me", headers=headers).status_code == 403


def test_a_malformed_team_id_is_a_bad_request(client, two_teams):
    _, auth = two_teams
    assert client.get("/api/v1/costs/", headers={**auth, "X-Team-Id": "not-a-uuid"}).status_code == 400


def test_the_role_follows_the_selected_team(client, two_teams):
    """An owner of A is only a viewer in B: an owner/admin write must be refused there."""
    ids, auth = two_teams
    budget = {"monthly_budget_usd": 100}
    assert (
        client.put(f"/api/v1/teams/{ids['B']}/budget", json=budget, headers={**auth, "X-Team-Id": ids["B"]}).status_code
        == 403
    )
    as_owner = client.put(f"/api/v1/teams/{ids['A']}/budget", json=budget, headers={**auth, "X-Team-Id": ids["A"]})
    assert as_owner.status_code == 200, as_owner.text


def test_onboarding_status_reports_the_selected_team(client, two_teams):
    ids, auth = two_teams
    assert client.get("/api/v1/onboarding/status", headers=auth).json()["role"] == "owner"
    selected = client.get("/api/v1/onboarding/status", headers={**auth, "X-Team-Id": ids["B"]}).json()
    assert (selected["role"], selected["can_manage"]) == ("viewer", False)
    assert client.get("/api/v1/onboarding/status", headers={**auth, "X-Team-Id": ids["C"]}).status_code == 403


def test_setup_and_the_integration_catalog_use_the_selected_team(client, two_teams):
    """Setup renames the team and creates its key, so it must not act on an arbitrary team."""
    ids, auth = two_teams
    in_b = {**auth, "X-Team-Id": ids["B"]}
    body = {"team_name": "Renamed", "api_key_name": "first"}
    assert client.get("/api/v1/plugins", headers=auth).status_code == 200
    assert client.get("/api/v1/plugins", headers=in_b).status_code == 403
    assert client.post("/api/v1/onboarding/welcome", json=body, headers=in_b).status_code == 403
    created = client.post("/api/v1/onboarding/welcome", json=body, headers=auth)
    assert created.status_code == 201, created.text
    assert created.json()["team_id"] == ids["A"]
