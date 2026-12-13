"""HLX-083: a rejected ingest shows up in the team's error log with its reason; other teams cannot see it."""

import pytest
from fastapi.testclient import TestClient

from app.core.db import get_db
from app.main import app
from app.models.ingestion_error import IngestionError
from app.models.team import Team
from app.models.team_api_key import TeamAPIKey


@pytest.fixture
def client(db_session):
    def _get_db():
        yield db_session

    app.dependency_overrides[get_db] = _get_db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)


def _team_with_key(db_session, name, scope="full"):
    team = Team(name=name)
    db_session.add(team)
    db_session.commit()
    raw = TeamAPIKey.generate_key()
    db_session.add(TeamAPIKey(team_id=team.id, key_name=f"{name} key", key_hash=TeamAPIKey.hash_key(raw), scope=scope))
    db_session.commit()
    return team, raw


def _bad_cost(client, key, cost="-5"):
    body = {"records": [{"date": "2026-01-01", "provider": "aws", "gpu_type": "a100", "cost_usd": cost}]}
    return client.post("/api/v1/ingest/cost", json=body, headers={"X-API-Key": key})


def _errors(client, key):
    return client.get("/api/v1/ingest/errors", headers={"X-API-Key": key})


def _add_key(db_session, team, scope):
    raw = TeamAPIKey.generate_key()
    db_session.add(TeamAPIKey(team_id=team.id, key_name=f"{scope} key", key_hash=TeamAPIKey.hash_key(raw), scope=scope))
    db_session.commit()
    return raw


def test_a_bad_ingest_appears_in_the_log_with_its_reason(client, db_session):
    team, ingest_key = _team_with_key(db_session, "Pipeline Team", scope="ingest")
    reader_key = _add_key(db_session, team, "full")
    assert _bad_cost(client, ingest_key).status_code == 422

    resp = _errors(client, reader_key)

    assert resp.status_code == 200
    [entry] = resp.json()["errors"]
    assert entry["endpoint"] == "cost"
    assert entry["key_name"] == "Pipeline Team key"
    assert "cost_usd" in entry["reason"]
    assert entry["created_at"]


def test_an_ingest_only_key_cannot_read_the_log(client, db_session):
    _, ingest_key = _team_with_key(db_session, "Scoped Team", scope="ingest")

    assert _errors(client, ingest_key).status_code in (401, 403)


def test_negative_amounts_are_a_clean_422_not_a_500(client, db_session):
    _, key = _team_with_key(db_session, "Negative Team")
    usage = {
        "metrics": [{"timestamp": "2026-01-01T00:00:00", "provider": "aws", "gpu_type": "a100", "gpu_hours": "-1"}]
    }

    assert _bad_cost(client, key, cost="0").status_code == 422
    assert client.post("/api/v1/ingest/usage", json=usage, headers={"X-API-Key": key}).status_code == 422


def test_another_team_cannot_see_it(client, db_session):
    _, key_a = _team_with_key(db_session, "Team A")
    _, key_b = _team_with_key(db_session, "Team B")
    assert _bad_cost(client, key_a).status_code == 422

    assert _errors(client, key_b).json()["errors"] == []
    assert len(_errors(client, key_a).json()["errors"]) == 1


def test_the_reason_never_echoes_what_was_submitted(client, db_session):
    _, key = _team_with_key(db_session, "Secret Team")
    assert _bad_cost(client, key, cost="hunter2-SECRET").status_code == 422

    stored = db_session.query(IngestionError).one()
    assert "hunter2" not in stored.reason


def test_a_malformed_body_is_logged_too(client, db_session):
    _, key = _team_with_key(db_session, "Json Team")
    resp = client.post(
        "/api/v1/ingest/usage", content="{not json", headers={"X-API-Key": key, "Content-Type": "application/json"}
    )
    assert resp.status_code == 422

    [entry] = _errors(client, key).json()["errors"]
    assert entry["endpoint"] == "usage"


def test_a_missing_or_wrong_key_logs_nothing(client, db_session):
    body = {"records": [{"date": "2026-01-01", "provider": "aws", "gpu_type": "a100", "cost_usd": "-1"}]}
    client.post("/api/v1/ingest/cost", json=body)
    client.post("/api/v1/ingest/cost", json=body, headers={"X-API-Key": "heliox_not_a_real_key"})

    assert db_session.query(IngestionError).count() == 0


def test_a_good_ingest_logs_nothing(client, db_session):
    _, key = _team_with_key(db_session, "Good Team")
    body = {"records": [{"date": "2026-01-01", "provider": "aws", "gpu_type": "a100", "cost_usd": "5"}]}
    assert client.post("/api/v1/ingest/cost", json=body, headers={"X-API-Key": key}).status_code == 200

    assert _errors(client, key).json()["errors"] == []


def test_the_log_keeps_only_the_newest_entries_per_team(client, db_session, monkeypatch):
    from app.services import ingestion_errors

    monkeypatch.setattr(ingestion_errors, "MAX_ENTRIES_PER_TEAM", 3)
    _, key = _team_with_key(db_session, "Noisy Team")
    for _ in range(5):
        _bad_cost(client, key)

    assert db_session.query(IngestionError).count() == 3


def test_pruning_keeps_the_newest_entries(client, db_session, monkeypatch):
    from app.services import ingestion_errors

    monkeypatch.setattr(ingestion_errors, "MAX_ENTRIES_PER_TEAM", 3)
    team, key = _team_with_key(db_session, "Order Team")
    for i in range(6):
        client.post(
            "/api/v1/ingest/cost",
            json={"records": [{"date": "2026-01-01", "provider": f"p{i}", "gpu_type": "a100", "cost_usd": "-1"}]},
            headers={"X-API-Key": key},
        )
    rows = ingestion_errors.list_errors(db_session, team.id, 10)
    assert len(rows) == 3
    assert rows[0].created_at >= rows[1].created_at >= rows[2].created_at


def test_multi_error_reasons_are_truncated_and_limit_is_bounded(client, db_session):
    team, key = _team_with_key(db_session, "Many Team")
    records = [{"date": "bad", "provider": "aws", "gpu_type": "a100", "cost_usd": "1"}] * 8
    client.post("/api/v1/ingest/cost", json={"records": records}, headers={"X-API-Key": key})

    [entry] = _errors(client, key).json()["errors"]
    assert "and 3 more" in entry["reason"]
    assert client.get("/api/v1/ingest/errors?limit=0", headers={"X-API-Key": key}).status_code == 422
    assert client.get("/api/v1/ingest/errors?limit=201", headers={"X-API-Key": key}).status_code == 422
