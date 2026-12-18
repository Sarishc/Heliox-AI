"""
Session JWTs: the app signs HS256 tokens and accepts nothing else.

Guards the PyJWT upgrade: valid tokens round-trip, while expired, tampered,
unsigned ("alg": "none"), other-algorithm and wrong-key tokens are rejected.
"""

import time

import jwt
import pytest

from app.auth.security import SECRET_KEY
from app.auth.sessions import live_claims, open_session
from app.models.user import User


@pytest.fixture
def token():
    return open_session(User(email="user@example.com", hashed_password="x"))


def _claims(token: str, **changes) -> dict:
    return jwt.decode(token, options={"verify_signature": False}) | changes


def test_valid_session_token_round_trips(token):
    assert jwt.get_unverified_header(token)["alg"] == "HS256"
    assert live_claims(token)["sub"] == "user@example.com"


def test_expired_token_is_rejected(token):
    assert live_claims(jwt.encode(_claims(token, exp=int(time.time()) - 5), SECRET_KEY, algorithm="HS256")) is None


def test_tampered_signature_is_rejected(token):
    header, payload, signature = token.split(".")
    flipped = ("A" if signature[0] != "A" else "B") + signature[1:]
    assert live_claims(f"{header}.{payload}.{flipped}") is None


def test_unsigned_token_is_rejected(token):
    assert live_claims(jwt.encode(_claims(token), key=None, algorithm="none")) is None


def test_other_hmac_algorithm_with_the_right_secret_is_rejected(token):
    assert live_claims(jwt.encode(_claims(token), SECRET_KEY, algorithm="HS512")) is None


def test_token_signed_with_another_secret_is_rejected(token):
    assert live_claims(jwt.encode(_claims(token), "x" * 64, algorithm="HS256")) is None


@pytest.mark.parametrize("claim", ["exp", "sub", "sid", "pwd"])
def test_token_without_a_required_claim_is_rejected(token, claim):
    """This includes tokens from before sessions had these limits: their owners sign in again."""
    claims = _claims(token)
    del claims[claim]
    assert live_claims(jwt.encode(claims, SECRET_KEY, algorithm="HS256")) is None
