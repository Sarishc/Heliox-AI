"""A 422 must not echo the submitted value back: on /auth/register that value is a password."""

import logging

from fastapi.testclient import TestClient

from app.main import app

_SECRET = "Pw-" + "x" * 80  # over max_length=72, so validation fails on the password itself


def test_validation_error_does_not_echo_password(caplog):
    client = TestClient(app)
    with caplog.at_level(logging.WARNING):
        response = client.post(
            "/api/v1/auth/register",
            json={"email": "redaction@example.com", "password": _SECRET, "full_name": "R"},
        )
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["details"], body
    assert all("input" not in error for error in body["details"])
    assert any(error["loc"][-1] == "password" for error in body["details"])
    assert _SECRET not in response.text
    assert _SECRET not in caplog.text
