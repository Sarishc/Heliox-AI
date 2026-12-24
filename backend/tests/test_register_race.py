"""A sign-up sent twice at once: both requests see no account, and the database refuses the second."""

from fastapi.testclient import TestClient

from app.core.db import get_db
from app.crud.user import user as crud_user
from app.main import app
from app.models.team import Team
from app.models.user import User

BODY = {"email": "twice@example.com", "password": "Twice12345!", "full_name": "Twice"}


def test_a_sign_up_that_loses_the_race_is_told_the_email_is_registered(db_session, monkeypatch):
    app.dependency_overrides[get_db] = lambda: db_session
    try:
        client = TestClient(app, raise_server_exceptions=False)
        assert client.post("/api/v1/auth/register", json=BODY).status_code == 201
        monkeypatch.setattr(crud_user, "get_by_email", lambda *a, **k: None)  # as the second request saw it
        second = client.post("/api/v1/auth/register", json=BODY)
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert second.status_code == 400
    assert second.json()["message"] == "Email already registered"
    assert db_session.query(User).filter_by(email=BODY["email"]).count() == 1
    assert db_session.query(Team).filter_by(name="Twice's Team").count() == 1
