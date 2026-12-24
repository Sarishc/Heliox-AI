"""HLX-032: without a confirmed email you can look around, but not invite, create keys or connect accounts."""

import json
import re

import pytest

from app.auth.confirmed_email import REFUSED
from app.models.oauth_identity import OAuthIdentity, OAuthProvider
from app.models.user import User
from app.services.email_notifications import settings as email_settings


@pytest.fixture
def outbox(tmp_path, monkeypatch):
    """Heliox can send email: it lands in this folder."""
    # The email module's own settings: another test may have made get_settings() build a new object
    monkeypatch.setattr(email_settings, "ENV", "dev")
    monkeypatch.setattr(email_settings, "RESEND_API_KEY", "")
    monkeypatch.setattr(email_settings, "EMAIL_DEV_OUTBOX_DIR", str(tmp_path))
    return tmp_path


def _waiting_actions(client):
    team = f"/api/v1/teams/{client.team_id}"
    key = {"team_id": client.team_id, "key_name": "k", "scope": "ingest"}
    connection = {"provider": "aws", "name": "aws", "config": {}}
    return {
        "invite": client.post(f"{team}/invites", json={"email": "new@acme-ml.dev", "role": "viewer"}),
        "key": client.post(f"{team}/api-keys", json=key),
        "first key": client.post("/api/v1/onboarding/welcome", json={"team_name": "T", "api_key_name": "k"}),
        **{
            path: client.post(f"/api/v1/integrations/{path}", json=connection)
            for path in ("connect", "aws/connect", "gcp/connect", "azure/connect", "aws/test", "gcp/test", "azure/test")
        },
    }


def _held_back(client):
    return {name for name, answer in _waiting_actions(client).items() if REFUSED in answer.text}


def test_every_waiting_action_opens_with_the_link_from_the_email(pg_api, outbox):
    person = pg_api.signed_in("new")
    actions = _waiting_actions(person)
    assert {name: answer.status_code for name, answer in actions.items()} == dict.fromkeys(actions, 403)
    assert _held_back(person) == set(actions)

    # Looking around works, sample data included
    assert person.get("/api/v1/me").json()["must_confirm_email"] is True
    assert person.get("/api/v1/costs/kpis").status_code == 200
    assert person.post("/api/v1/sample-data").status_code == 200

    [mail] = [json.loads(f.read_text()) for f in outbox.glob("*.json")]
    token = re.search(r"verify-email\?token=([\w-]+)", mail["html"]).group(1)
    assert pg_api.anonymous().get(f"/api/v1/auth/verify-email?token={token}").status_code == 200
    assert person.get("/api/v1/me").json()["must_confirm_email"] is False
    assert _held_back(person) == set()


def test_nothing_waits_where_heliox_cannot_send_email(pg_api, outbox, monkeypatch):
    monkeypatch.setattr(email_settings, "EMAIL_DEV_OUTBOX_DIR", "")
    assert _held_back(pg_api.signed_in("offline")) == set()


@pytest.mark.parametrize("own_address", [True, False])
def test_google_vouches_only_for_the_accounts_own_address(pg_api, outbox, own_address):
    person = pg_api.signed_in("google")
    with pg_api.session() as db:
        user = db.query(User).filter(User.email == person.email).one()
        db.add(
            OAuthIdentity(
                team_id=person.team_id,
                user_id=user.id,
                provider=OAuthProvider.GOOGLE,
                provider_user_id=person.email,
                email=person.email.upper() if own_address else "someone@else.dev",
                email_verified=True,
            )
        )
        db.commit()
    assert person.get("/api/v1/me").json()["must_confirm_email"] is not own_address


def test_an_unconfirmed_admins_existing_key_still_connects(pg_api, outbox, monkeypatch):
    with monkeypatch.context() as before:
        before.setattr(email_settings, "EMAIL_DEV_OUTBOX_DIR", "")
        person = pg_api.signed_in("older")
        key = {"team_id": person.team_id, "key_name": "k", "scope": "ingest"}
        old = person.post(f"/api/v1/teams/{person.team_id}/api-keys", json=key).json()
    row = {"date": "2026-12-01", "provider": "aws", "gpu_type": "a100", "cost_usd": 5}
    sent = pg_api.anonymous().post(
        "/api/v1/ingest/cost", json={"records": [row]}, headers={"X-API-Key": old["api_key"]}
    )
    assert sent.status_code == 200


def test_a_password_reset_link_confirms_the_address_too(db_session):
    from app.crud.user import user as crud_user
    from app.schemas.user import UserCreate

    person = crud_user.create(
        db_session, obj_in=UserCreate(email="r@acme-ml.dev", password="Str0ngPass!23", full_name="R")
    )
    crud_user.create_email_verification_token(db_session, user=person)
    assert crud_user.reset_password(db_session, user=person, new_password="An0therPass!23").email_verified is True
