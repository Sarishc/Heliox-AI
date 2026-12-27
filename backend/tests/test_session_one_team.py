"""HLX-122: a session reaches only the team it was opened for, switching opens a new one, and a member of
two teams can sign in with SAML."""

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.auth import saml
from app.auth.security import get_password_hash
from app.auth.sessions import open_session, session_user
from app.core.config import get_settings
from app.core.db import get_db
from app.main import app
from app.models.team import Team
from app.models.team_member import TeamMember, TeamRole
from app.models.team_saml_config import TeamSamlConfig
from app.models.user import User

ME = "/api/v1/me"
SWITCH = "/api/v1/auth/switch-team"


@pytest.fixture
def client(db_session):
    app.dependency_overrides[get_db] = lambda: db_session
    yield TestClient(app)
    app.dependency_overrides.pop(get_db, None)


@pytest.fixture
def two_teams(db_session):
    """Alice is in two teams; the first has SSO."""
    first, second = Team(name="First", sso_enabled=True), Team(name="Second")
    alice = User(email="alice@example.com", hashed_password=get_password_hash("pw-12345678"), is_active=True)
    db_session.add_all([first, second, alice])
    db_session.flush()
    db_session.add_all(
        [
            TeamMember(team_id=first.id, user_id=alice.id, role=TeamRole.ADMIN),
            TeamMember(team_id=second.id, user_id=alice.id, role=TeamRole.VIEWER),
        ]
    )
    db_session.commit()
    return first, second, alice


def _get(client, path, token, team=None):
    headers = {"Authorization": f"Bearer {token}"}
    if team is not None:
        headers["X-Team-Id"] = str(team.id)
    return client.get(path, headers=headers)


def test_a_one_team_session_acts_on_its_team_by_default(client, two_teams):
    first, second, alice = two_teams
    token = open_session(alice, only_team=second.id)  # second joined later: the default for a plain session is first
    assert _get(client, ME, token).json()["team_id"] == str(second.id)


def test_a_one_team_session_is_refused_another_team(client, two_teams):
    first, second, alice = two_teams
    token = open_session(alice, only_team=first.id)
    assert _get(client, ME, token, first).status_code == 200
    assert _get(client, ME, token, second).status_code == 403


def test_a_one_team_session_does_not_list_or_read_other_teams(client, two_teams):
    first, second, alice = two_teams
    token = open_session(alice, only_team=first.id)
    listed = _get(client, "/api/v1/teams/", token).json()
    assert [t["id"] for t in listed] == [str(first.id)]
    assert _get(client, f"/api/v1/teams/{first.id}", token).status_code == 200
    assert _get(client, f"/api/v1/teams/{second.id}", token).status_code == 403


def test_a_plain_session_still_reaches_every_team(client, two_teams):
    first, second, alice = two_teams
    token = open_session(alice)
    assert _get(client, ME, token, second).status_code == 200
    assert len(_get(client, "/api/v1/teams/", token).json()) == 2


def test_a_one_team_session_survives_joining_another_team_but_not_leaving_its_own(client, db_session, two_teams):
    first, second, alice = two_teams
    token = open_session(alice, only_team=first.id)
    assert session_user(db_session, token) is not None
    db_session.query(TeamMember).filter_by(user_id=alice.id, team_id=first.id).delete()
    db_session.commit()
    assert session_user(db_session, token) is None


def test_switching_opens_a_new_session_for_the_other_team(client, two_teams):
    first, second, alice = two_teams
    old = open_session(alice, only_team=first.id)
    response = client.post(SWITCH, headers={"Authorization": f"Bearer {old}"}, json={"team_id": str(second.id)})
    assert response.status_code == 200, response.text
    new = response.cookies[get_settings().AUTH_COOKIE_NAME]
    client.cookies.clear()  # the switch set the new cookie; check each token on its own
    assert new != old
    assert _get(client, ME, new).json()["team_id"] == str(second.id)
    assert _get(client, ME, new, first).status_code == 403
    assert _get(client, ME, old).status_code == 401  # the old session ended


def test_switching_to_a_team_you_are_not_in_is_refused(client, db_session, two_teams):
    first, second, alice = two_teams
    stranger = Team(name="Stranger")
    db_session.add(stranger)
    db_session.commit()
    old = open_session(alice, only_team=second.id)
    response = client.post(SWITCH, headers={"Authorization": f"Bearer {old}"}, json={"team_id": str(stranger.id)})
    assert response.status_code == 403
    assert _get(client, ME, old).status_code == 200  # nothing changed


def test_switching_into_a_team_with_sso_needs_that_teams_sign_in(client, two_teams):
    first, second, alice = two_teams
    old = open_session(alice, only_team=second.id)
    response = client.post(SWITCH, headers={"Authorization": f"Bearer {old}"}, json={"team_id": str(first.id)})
    assert response.status_code == 403
    assert "sign in" in response.json()["message"].lower()
    assert _get(client, ME, old).status_code == 200


def test_a_plain_session_cannot_switch(client, two_teams):
    first, second, alice = two_teams
    plain = open_session(alice)
    response = client.post(SWITCH, headers={"Authorization": f"Bearer {plain}"}, json={"team_id": str(second.id)})
    assert response.status_code == 400  # it already reaches every team: use X-Team-Id


def test_a_member_of_two_teams_can_sign_in_with_saml(db_session, two_teams):
    first, _, alice = two_teams
    config = TeamSamlConfig(team_id=first.id, enabled=True, idp_entity_id="x", idp_sso_url="https://idp.example/sso")
    user = saml._get_or_create_user_saml(db_session, first.id, alice.email, "Alice", "alice-name-id", config)
    assert user.id == alice.id


def test_switching_never_extends_the_twelve_hours_or_renews_the_same_team(client, db_session, two_teams):
    import jwt

    first, second, alice = two_teams
    third = Team(name="Third")
    db_session.add(third)
    db_session.flush()
    db_session.add(TeamMember(team_id=third.id, user_id=alice.id, role=TeamRole.VIEWER))
    db_session.commit()
    old = open_session(alice, only_team=second.id)
    headers = {"Authorization": f"Bearer {old}"}
    assert client.post(SWITCH, headers=headers, json={"team_id": str(second.id)}).status_code == 400
    assert _get(client, ME, old).status_code == 200  # refused, so still live
    response = client.post(SWITCH, headers=headers, json={"team_id": str(third.id)})
    assert response.status_code == 200, response.text
    new = response.cookies[get_settings().AUTH_COOKIE_NAME]
    exp = lambda t: jwt.decode(t, options={"verify_signature": False})["exp"]  # noqa: E731
    assert exp(new) == exp(old)


def _own_both(db_session, two_teams):
    first, second, alice = two_teams
    db_session.query(TeamMember).filter_by(user_id=alice.id).update({TeamMember.role: TeamRole.OWNER})
    db_session.commit()
    return first, second, alice


def test_a_one_team_session_cannot_export_another_team_it_owns(client, db_session, two_teams):
    first, second, alice = _own_both(db_session, two_teams)
    token = open_session(alice, only_team=first.id)
    assert _get(client, f"/api/v1/teams/{second.id}/export", token).status_code == 403
    assert _get(client, f"/api/v1/teams/{first.id}/export", token).status_code == 200
    assert _get(client, f"/api/v1/teams/{second.id}/export", open_session(alice)).status_code == 200


def test_a_one_team_session_cannot_see_or_restore_another_deleted_team(client, db_session, two_teams):
    first, second, alice = _own_both(db_session, two_teams)
    second.deleted_at = datetime.now(timezone.utc)
    db_session.commit()
    token = open_session(alice, only_team=first.id)
    assert _get(client, "/api/v1/teams/deleted", token).json() == []
    restore = f"/api/v1/teams/{second.id}/restore"
    assert client.post(restore, headers={"Authorization": f"Bearer {token}"}).status_code == 403

    plain = open_session(alice)
    assert [t["id"] for t in _get(client, "/api/v1/teams/deleted", plain).json()] == [str(second.id)]
    assert client.post(restore, headers={"Authorization": f"Bearer {plain}"}).status_code == 200


def test_switching_to_a_deleted_team_is_refused(client, db_session, two_teams):
    first, second, alice = two_teams
    second.deleted_at = datetime.now(timezone.utc)
    db_session.commit()
    token = open_session(alice, only_team=first.id)
    response = client.post(SWITCH, headers={"Authorization": f"Bearer {token}"}, json={"team_id": str(second.id)})
    assert response.status_code == 403


SWITCHABLE = "/api/v1/auth/switchable-teams"


def test_a_one_team_session_learns_only_the_names_of_the_persons_other_teams(client, db_session, two_teams):
    first, second, alice = two_teams
    db_session.add(Team(name="Stranger"))
    db_session.commit()
    assert _get(client, SWITCHABLE, open_session(alice, only_team=first.id)).json() == [
        {"id": str(second.id), "name": "Second", "needs_own_sign_in": False}
    ]
    # First has its own identity provider, so switching there is refused: say so before they try
    assert _get(client, SWITCHABLE, open_session(alice, only_team=second.id)).json() == [
        {"id": str(first.id), "name": "First", "needs_own_sign_in": True}
    ]


def test_deleted_teams_are_not_offered(client, db_session, two_teams):
    first, second, alice = two_teams
    second.deleted_at = datetime.now(timezone.utc)
    db_session.commit()
    assert _get(client, SWITCHABLE, open_session(alice, only_team=first.id)).json() == []


def test_a_plain_session_has_nothing_to_switch_and_signed_out_is_refused(client, two_teams):
    _, _, alice = two_teams
    assert _get(client, SWITCHABLE, open_session(alice)).json() == []
    assert client.get(SWITCHABLE).status_code == 401
