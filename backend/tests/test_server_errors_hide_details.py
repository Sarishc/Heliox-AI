"""HLX-015: a 500 says what failed, not why; the cause goes to the log with the same request ID."""

import ast
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.routes import billing
from app.core.db import get_db
from app.main import app
from app.models.billing import TeamSubscription
from app.models.team import Team
from app.models.team_api_key import TeamAPIKey
from app.services.assistant import AssistantQueryService
from app.services.forecasting import ForecastingService

SECRET = "psycopg2 could not connect to postgresql://heliox:hunter2@10.0.0.5/heliox"
ROUTES = Path(billing.__file__).parent


def _fail(*args, **kwargs):
    raise RuntimeError(SECRET)


@pytest.fixture
def client(db_session, monkeypatch):
    team = Team(name="Errors Team")
    db_session.add(team)
    db_session.flush()
    plain = TeamAPIKey.generate_key()
    key = TeamAPIKey(team_id=team.id, key_name="full", key_hash=TeamAPIKey.hash_key(plain))
    db_session.add_all([key, TeamSubscription(team_id=team.id, stripe_customer_id="cus_test")])
    db_session.commit()
    monkeypatch.setattr(AssistantQueryService, "handle", _fail)
    monkeypatch.setattr(ForecastingService, "forecast_usage", _fail)
    monkeypatch.setattr(ForecastingService, "forecast_spend", _fail)
    monkeypatch.setattr(billing, "get_price_id_for_plan", lambda plan: "price_test")
    monkeypatch.setattr(billing, "create_checkout_session", _fail)
    monkeypatch.setattr(billing, "create_customer_portal_session", _fail)
    monkeypatch.setattr(billing, "_require_stripe", lambda: None)
    app.dependency_overrides[get_db] = lambda: db_session
    yield TestClient(app, headers={"X-API-Key": plain}, raise_server_exceptions=False)
    app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "method, path, body",
    [
        ("POST", "/assistant/query", {"question": "What did we spend?"}),
        ("GET", "/forecast/usage", None),
        ("GET", "/forecast/spend", None),
        (
            "POST",
            "/billing/create-checkout-session",
            {"plan": "growth", "success_url": "http://localhost:3000/ok", "cancel_url": "http://localhost:3000/no"},
        ),
        ("POST", "/billing/create-portal-session", {"return_url": "http://localhost:3000"}),
    ],
)
def test_a_500_hides_the_cause_and_logs_it(client, caplog, method, path, body):
    response = client.request(method, f"/api/v1{path}", json=body)

    assert response.status_code == 500, response.text
    assert "hunter2" not in response.text and "psycopg2" not in response.text
    assert response.json()["request_id"]
    assert SECRET in caplog.text


def test_no_route_puts_an_exception_into_a_500():
    """`detail=` of a 500 must be fixed text, never built from the caught exception."""
    offenders = []
    for path in ROUTES.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if not (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "HTTPException"):
                continue
            args = {k.arg: k.value for k in node.keywords}
            if "500" not in ast.unparse(args.get("status_code", ast.Constant(None))):
                continue
            names = {n.id for n in ast.walk(args.get("detail", ast.Constant(None))) if isinstance(n, ast.Name)}
            if names & {"e", "exc", "err", "error"}:
                offenders.append(f"{path.name}:{node.lineno}")
    assert not offenders, offenders
