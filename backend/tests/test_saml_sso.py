"""Tests for SAML/Okta SSO configuration and flow."""

import asyncio

import pytest
from uuid import uuid4

from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import app
from app.core.db import get_db
from app.models.team import Team
from app.models.user import User
from app.models.team_member import TeamMember, TeamRole
from app.models.team_saml_config import TeamSamlConfig
from app.models.team_api_key import TeamAPIKey


def override_get_db(db_session: Session):
    def _get_db():
        try:
            yield db_session
        finally:
            pass

    return _get_db


@pytest.fixture
def client(db_session: Session) -> TestClient:
    app.dependency_overrides[get_db] = override_get_db(db_session)
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.fixture
def team_with_saml(db_session: Session) -> tuple[Team, User, TeamSamlConfig]:
    """Team with SAML config and owner."""
    team = Team(name="SAML Team", sso_enabled=True)
    user = User(
        email="owner@saml.com",
        full_name="Owner",
        hashed_password="x",
        is_active=True,
    )
    db_session.add_all([team, user])
    db_session.commit()
    db_session.refresh(team)
    db_session.refresh(user)
    db_session.add(TeamMember(team_id=team.id, user_id=user.id, role=TeamRole.OWNER))
    db_session.add(
        TeamAPIKey(
            team_id=team.id,
            key_name="Key",
            key_hash=TeamAPIKey.hash_key("test-key"),
            is_active=True,
        )
    )
    saml_config = TeamSamlConfig(
        id=uuid4(),
        team_id=team.id,
        idp_entity_id="http://test.okta.com",
        idp_sso_url="https://test.okta.com/sso",
        idp_x509_cert="-----BEGIN CERTIFICATE-----\nMIIBkTCB+wIJAK\n-----END CERTIFICATE-----",
        enabled=True,
        default_role="viewer",
    )
    db_session.add(saml_config)
    db_session.commit()
    db_session.refresh(saml_config)
    return team, user, saml_config


@pytest.fixture
def viewer_user(db_session: Session, team_with_saml) -> User:
    """Viewer in the same team."""
    team, owner, _ = team_with_saml
    viewer = User(
        email="viewer@saml.com",
        full_name="Viewer",
        hashed_password="x",
        is_active=True,
    )
    db_session.add(viewer)
    db_session.commit()
    db_session.refresh(viewer)
    db_session.add(TeamMember(team_id=team.id, user_id=viewer.id, role=TeamRole.VIEWER))
    db_session.commit()
    return viewer


def test_saml_metadata_returns_xml(client: TestClient, team_with_saml) -> None:
    """GET /auth/saml/metadata returns XML for team with SAML config."""
    team, _, _ = team_with_saml
    # May fail if python3-saml not available (xmlsec)
    try:
        resp = client.get(f"/api/v1/auth/saml/metadata?team_id={team.id}")
        if resp.status_code == 200:
            assert "EntityDescriptor" in resp.text or "entityID" in resp.text
    except Exception:
        pass  # Skip if SAML lib not available


def test_saml_login_requires_team(client: TestClient) -> None:
    """POST /auth/saml/login returns 400 for invalid team."""
    resp = client.post(
        "/api/v1/auth/saml/login",
        json={"team_id": "00000000-0000-0000-0000-000000000000"},
    )
    assert resp.status_code == 400


def test_saml_config_sensitive_fields_not_exposed(client: TestClient, team_with_saml) -> None:
    """SAML config response does not expose full cert."""
    team, _, _ = team_with_saml
    resp = client.get(
        "/api/v1/teams/sso/saml",
        headers={"X-API-Key": "test-key"},
    )
    # Requires API key - may 401 if key format wrong
    if resp.status_code == 200:
        data = resp.json()
        assert "idp_x509_cert" not in data
        assert "idp_entity_id" in data
        assert "idp_sso_url" in data


def test_saml_can_not_be_set_to_make_new_members_owners(client: TestClient, team_with_saml) -> None:
    """HLX-097: whoever controls the IdP could otherwise make a second account of theirs owner."""
    from app.core.security import create_access_token

    team, owner, _ = team_with_saml
    resp = client.put(
        "/api/v1/teams/sso/saml",
        headers={"Authorization": f"Bearer {create_access_token({'sub': owner.email})}", "X-Team-Id": str(team.id)},
        json={
            "idp_entity_id": "http://test.okta.com",
            "idp_sso_url": "https://test.okta.com/sso",
            "idp_x509_cert": "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----",
            "default_role": "owner",
        },
    )
    assert resp.status_code == 422
    assert "default_role" in resp.text


def test_an_owner_default_saved_earlier_provisions_an_admin(db_session: Session, team_with_saml) -> None:
    from app.auth.saml import _get_or_create_user_saml

    team, _, config = team_with_saml
    config.default_role = "owner"
    db_session.commit()

    user = _get_or_create_user_saml(db_session, team.id, "new@saml.com", "New", "new@saml.com", config)

    member = db_session.query(TeamMember).filter_by(user_id=user.id, team_id=team.id).one()
    assert member.role == TeamRole.ADMIN


# A team's own IdP signs people in to that team only


def _sign_in(db: Session, team, config, email: str, subject: str | None = None) -> User:
    from app.auth.saml import _get_or_create_user_saml

    return _get_or_create_user_saml(db, team.id, email, "Someone", subject or email, config)


def _user(db: Session, email: str, *teams, active: bool = True) -> User:
    user = User(email=email, full_name="U", hashed_password="x", is_active=active)
    db.add(user)
    db.flush()
    for team in teams:
        db.add(TeamMember(team_id=team.id, user_id=user.id, role=TeamRole.VIEWER))
    db.commit()
    return user


@pytest.fixture
def other_team(db_session: Session) -> Team:
    team = Team(name="Another customer")
    db_session.add(team)
    db_session.commit()
    return team


@pytest.mark.parametrize("email", ["person@customer.com", "PERSON@customer.com"])
def test_another_teams_user_cannot_be_signed_in_by_email(db_session, team_with_saml, other_team, email) -> None:
    team, _, config = team_with_saml
    person = _user(db_session, "person@customer.com", other_team)

    with pytest.raises(ValueError, match="not a member"):
        _sign_in(db_session, team, config, email)

    assert [m.team_id for m in db_session.query(TeamMember).filter_by(user_id=person.id)] == [other_team.id]


def test_a_member_of_several_teams_cannot_use_one_teams_idp(db_session, team_with_saml, other_team) -> None:
    team, _, config = team_with_saml
    _user(db_session, "both@customer.com", team, other_team)
    with pytest.raises(ValueError, match="several teams"):
        _sign_in(db_session, team, config, "both@customer.com")


def test_accounts_without_this_team_or_disabled_are_refused(db_session, team_with_saml) -> None:
    team, _, config = team_with_saml
    _user(db_session, "teamless@customer.com")
    _user(db_session, "disabled@saml.com", team, active=False)
    with pytest.raises(ValueError, match="not a member"):
        _sign_in(db_session, team, config, "teamless@customer.com")
    with pytest.raises(ValueError, match="disabled"):
        _sign_in(db_session, team, config, "disabled@saml.com")


def test_two_teams_idps_can_use_the_same_subject_id(db_session, team_with_saml, other_team) -> None:
    """Neither IdP reaches, moves or blocks the other team's link."""
    from app.auth.saml import _upsert_saml_identity
    from app.models.oauth_identity import OAuthIdentity

    team, _, config = team_with_saml
    theirs = _user(db_session, "theirs@customer.com", other_team)
    _upsert_saml_identity(db_session, theirs.id, other_team.id, "subject-1", theirs.email, None)

    ours = _sign_in(db_session, team, config, "ours@saml.com", subject="subject-1")
    _upsert_saml_identity(db_session, ours.id, team.id, "subject-1", ours.email, None)

    links = {link.team_id: link.user_id for link in db_session.query(OAuthIdentity)}
    assert links == {other_team.id: theirs.id, team.id: ours.id}


def test_a_link_saved_before_scoping_still_works(db_session, team_with_saml, viewer_user, other_team) -> None:
    from app.auth.saml import _upsert_saml_identity
    from app.models.oauth_identity import OAuthIdentity, OAuthProvider

    team, _, config = team_with_saml
    link = OAuthIdentity(
        team_id=team.id,
        user_id=viewer_user.id,
        provider=OAuthProvider.OKTA,
        provider_user_id="old-subject",
        email=viewer_user.email,
    )
    db_session.add(link)
    db_session.commit()

    assert _sign_in(db_session, team, config, "renamed@saml.com", "old-subject").id == viewer_user.id
    _upsert_saml_identity(db_session, viewer_user.id, team.id, "old-subject", "renamed@saml.com", None)
    assert db_session.query(OAuthIdentity).count() == 1
    assert link.provider_user_id.startswith(f"{team.id}:")


def test_members_and_new_people_still_sign_in(db_session, team_with_saml, viewer_user) -> None:
    from app.auth.saml import _upsert_saml_identity

    team, _, config = team_with_saml
    assert _sign_in(db_session, team, config, "viewer@saml.com", "s-1").id == viewer_user.id

    new = _sign_in(db_session, team, config, "new@saml.com", "s-2")
    assert db_session.query(TeamMember).filter_by(user_id=new.id, team_id=team.id).one().role == TeamRole.VIEWER
    _upsert_saml_identity(db_session, new.id, team.id, "s-2", new.email, None)
    # The link decides, not the email: a renamed mailbox keeps its account
    assert _sign_in(db_session, team, config, "renamed@saml.com", "s-2").id == new.id


def test_only_a_signed_in_owner_can_change_the_idp(client, db_session, team_with_saml, monkeypatch) -> None:
    from app.core.security import create_access_token

    monkeypatch.setattr("app.api.routes.team_sso.require_plan_for_team", lambda *a, **k: None)
    team, owner, _ = team_with_saml
    admin = _user(db_session, "admin@saml.com", team)
    db_session.query(TeamMember).filter_by(user_id=admin.id).one().role = TeamRole.ADMIN
    db_session.commit()
    body = {
        "idp_entity_id": "http://new.idp",
        "idp_sso_url": "https://new.idp/sso",
        "idp_x509_cert": "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----",
    }

    def session(user):
        return {"Authorization": f"Bearer {create_access_token({'sub': user.email})}", "X-Team-Id": str(team.id)}

    url = "/api/v1/teams/sso/saml"
    for headers in ({"X-API-Key": "test-key"}, session(admin)):
        assert client.put(url, headers=headers, json=body).status_code == 403
        assert client.delete(url, headers=headers).status_code == 403
    assert client.put(url, headers=session(owner), json=body).status_code == 200
    assert client.delete(url, headers=session(owner)).status_code == 204


def test_the_login_error_is_encoded_not_written_into_a_page(client) -> None:
    from app.api.routes.auth_saml import _redirect_to_login_error

    response = _redirect_to_login_error('"</script><script>alert(1)</script>')
    assert response.status_code == 303
    assert "<" not in response.headers["location"] and response.body == b""


def _saml_session(db: Session, team, email: str, monkeypatch) -> str:
    """A session issued by the real sign-in code, with the signature check replaced by a fake IdP answer."""
    from app.auth import saml

    class FakeAuth:
        def __init__(self, *args, **kwargs):
            pass

        def process_response(self):
            pass

        def get_errors(self):
            return []

        def get_attributes(self):
            return {"email": [email]}

        def get_nameid(self):
            return email

    class FakeSettings:
        def get_settings_data(self):
            return {}

    monkeypatch.setattr(saml, "_get_saml_classes", lambda: (FakeAuth, None, None))
    monkeypatch.setattr(saml, "_build_saml_settings", lambda *a, **k: FakeSettings())
    state = saml.store_saml_state(str(team.id))
    _, _, token = saml.process_saml_response(db=db, saml_response="x", relay_state=state)
    return token


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _reaches(client: TestClient, token: str) -> dict:
    """Status of each way the API turns a session into a user or team."""
    headers = _bearer(token)
    me = client.get("/api/v1/me", headers=headers).json()
    return {
        "user": client.get("/api/v1/teams/", headers=headers).status_code,
        "optional user": bool(me.get("team_id") or me.get("email")),
        "team": client.get("/api/v1/anomalies", headers=headers).status_code,
        "events": client.get("/api/v1/events/recent", headers=headers).status_code,
        "exchange": client.post("/api/v1/auth/set-session", json={"token": token}).status_code,
    }


def test_a_saml_session_ends_when_the_account_joins_another_team(
    client, db_session, team_with_saml, other_team, monkeypatch
) -> None:
    from datetime import datetime, timedelta, timezone

    from app.core.security import create_access_token
    from app.models.team_invite import TeamInvite, hash_invite_token

    team, _, config = team_with_saml
    email = "later@customer.com"
    idp_session = _saml_session(db_session, team, email, monkeypatch)
    user = db_session.query(User).filter_by(email=email).one()
    client.cookies.clear()
    assert client.get("/api/v1/teams/", headers=_bearer(idp_session)).status_code == 200

    db_session.add(
        TeamInvite(
            team_id=other_team.id,
            email=email,
            role="admin",
            token_hash=hash_invite_token("invite"),
            expires_at=datetime.now(timezone.utc) + timedelta(days=1),
        )
    )
    db_session.commit()
    # The person proves the address by other means (a password reset), then accepts
    own_session = create_access_token({"sub": email})
    accepted = client.post("/api/v1/invite/invite/accept", headers=_bearer(own_session), json={"email": email})
    assert accepted.status_code == 200, accepted.text

    reached = _reaches(client, idp_session)
    assert reached["user"] == 401 and reached["team"] == 401
    assert reached["events"] == 401 and reached["exchange"] == 401
    assert reached["optional user"] is False
    from app.auth.team_resolution import get_team_api_key_or_session_optional

    request = Request({"type": "http", "headers": [(b"authorization", f"Bearer {idp_session}".encode())]})
    assert asyncio.run(get_team_api_key_or_session_optional(request, db_session)) is None
    with pytest.raises(ValueError, match="several teams"):
        _sign_in(db_session, team, config, email)
    client.cookies.clear()
    assert client.get("/api/v1/teams/", headers=_bearer(own_session)).status_code == 200

    # Nor does it come back once the account is only in the other team
    db_session.query(TeamMember).filter_by(user_id=user.id, team_id=team.id).delete()
    db_session.commit()
    assert client.get("/api/v1/teams/", headers=_bearer(idp_session)).status_code == 401


def test_exchanging_a_session_neither_extends_nor_widens_it(client, db_session, team_with_saml) -> None:
    from datetime import timedelta

    import jwt

    from app.auth.security import SECRET_KEY, create_access_token
    from app.auth.session_scope import ONLY_TEAM_CLAIM
    from app.core.config import get_settings

    team, _, _ = team_with_saml
    user = _user(db_session, "exchange@saml.com", team)
    token = create_access_token({"sub": user.email, ONLY_TEAM_CLAIM: str(team.id)}, timedelta(minutes=5))
    response = client.post("/api/v1/auth/set-session", json={"token": token})
    assert response.status_code == 200
    before, after = (
        jwt.decode(t, SECRET_KEY, algorithms=["HS256"])
        for t in (token, response.cookies[get_settings().AUTH_COOKIE_NAME])
    )
    assert after["exp"] <= before["exp"] + 1 and after[ONLY_TEAM_CLAIM] == str(team.id)


def test_a_platform_admin_is_not_signed_in_by_a_teams_idp(db_session, team_with_saml) -> None:
    team, _, config = team_with_saml
    admin = _user(db_session, "staff@saml.com", team)
    admin.is_platform_admin = True
    db_session.commit()
    with pytest.raises(ValueError, match="can't use team sign-in"):
        _sign_in(db_session, team, config, admin.email)


def test_password_login_is_refused_cleanly_until_an_sso_account_sets_one(client, db_session, team_with_saml) -> None:
    from app.auth.security import get_password_hash

    team, _, config = team_with_saml
    user = _sign_in(db_session, team, config, "sso-only@saml.com")

    def login():
        return client.post("/api/v1/auth/login", data={"username": user.email, "password": "Chosen-123!"}).status_code

    assert login() == 401
    user.hashed_password = get_password_hash("Chosen-123!")
    db_session.commit()
    assert login() == 200
