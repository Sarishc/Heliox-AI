"""Billing endpoints answer clearly when Stripe, or its setup, fails."""

import pytest
import stripe
from fastapi.testclient import TestClient

from app.api.routes import billing
from app.billing import stripe_client
from app.core.db import get_db
from app.main import app
from app.models.billing import BillingPlan, TeamSubscription
from app.models.team import Team
from app.models.team_api_key import TeamAPIKey

KEY = "sk_test_billing_errors"
CHECKOUT = {"plan": "growth", "success_url": "https://app.test/ok", "cancel_url": "https://app.test/no"}


@pytest.fixture
def team(db_session):
    team = Team(name="Billing Errors")
    db_session.add(team)
    db_session.flush()
    db_session.add(TeamAPIKey(team_id=team.id, key_name="k", key_hash=TeamAPIKey.hash_key(KEY), is_active=True))
    db_session.commit()
    return team


@pytest.fixture
def client(db_session, team, monkeypatch):
    monkeypatch.setattr(stripe_client.settings, "STRIPE_PRICE_ID_GROWTH", "price_growth")
    app.dependency_overrides[get_db] = lambda: db_session
    try:
        yield TestClient(app, headers={"X-API-Key": KEY}, raise_server_exceptions=False)
    finally:
        app.dependency_overrides.pop(get_db, None)


def _subscribe(db_session, team):
    db_session.add(TeamSubscription(team_id=team.id, stripe_customer_id="cus_1", plan=BillingPlan.FREE))
    db_session.commit()


def _refuse(*_args, **_kwargs):
    raise stripe.AuthenticationError("Invalid API Key provided: sk_test_secret")


@pytest.mark.parametrize("has_customer", [False, True])
@pytest.mark.parametrize(
    "path, body",
    [("/api/v1/billing/upgrade", None), ("/api/v1/billing/create-checkout-session", CHECKOUT)],
)
def test_an_invalid_stripe_key_answers_502_without_details(
    client, db_session, team, monkeypatch, path, body, has_customer
):
    monkeypatch.setattr(stripe.Customer, "create", _refuse)
    monkeypatch.setattr(stripe.checkout.Session, "create", _refuse)
    if has_customer:
        _subscribe(db_session, team)

    response = client.post(path, json=body)

    assert response.status_code == 502
    assert "payment provider" in response.json()["message"]
    assert "sk_test_secret" not in response.text
    assert db_session.query(TeamSubscription).count() == int(has_customer)


def test_the_customer_portal_answers_502_when_stripe_refuses(client, db_session, team, monkeypatch):
    monkeypatch.setattr(stripe.billing_portal.Session, "create", _refuse)
    _subscribe(db_session, team)
    response = client.post("/api/v1/billing/create-portal-session", json={"return_url": "https://app.test/billing"})
    assert response.status_code == 502
    assert "sk_test_secret" not in response.text


def test_the_plan_can_be_read_while_stripe_refuses(client, monkeypatch):
    monkeypatch.setattr(stripe.Customer, "create", _refuse)
    response = client.get("/api/v1/billing/subscription")
    assert response.status_code == 200
    assert response.json()["plan"] == "free"


def test_a_plan_without_a_price_answers_503_before_creating_a_customer(client, monkeypatch):
    monkeypatch.setattr(stripe_client.settings, "STRIPE_PRICE_ID_GROWTH", None)
    monkeypatch.setattr(stripe.Customer, "create", lambda **_: pytest.fail("no customer may be created"))
    response = client.post("/api/v1/billing/upgrade")
    assert response.status_code == 503
    assert "growth plan" in response.json()["message"]


def test_upgrade_gives_stripe_full_addresses(client, db_session, team, monkeypatch):
    """Stripe refuses a path such as /billing."""
    sent = {}

    class Opened:
        id = "cs_1"
        url = "https://checkout.stripe.test/cs_1"

    monkeypatch.setattr(stripe.checkout.Session, "create", lambda **kwargs: sent.update(kwargs) or Opened())
    monkeypatch.setattr(billing.settings, "FRONTEND_URL", "https://app.example.test/")
    _subscribe(db_session, team)

    response = client.post("/api/v1/billing/upgrade")

    assert response.json() == {"checkout_url": Opened.url}
    assert sent["success_url"] == "https://app.example.test/billing?upgraded=true"
    assert sent["cancel_url"] == "https://app.example.test/billing"
