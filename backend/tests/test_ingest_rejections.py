"""HLX-083: a team's refused ingest requests are logged with reason, key and time, for its admins only."""

import json

import pytest
from fastapi.testclient import TestClient

from app.core.db import get_db
from app.main import app
from app.models.ingest_rejection import IngestRejection
from app.models.team import Team
from app.models.team_api_key import TeamAPIKey
from app.services import ingest_rejections
from app.services.cost_ingestion import CostIngestionService, IngestionResult

GOOD = {"date": "2026-03-01", "provider": "aws", "gpu_type": "a100", "cost_usd": 100}


@pytest.fixture
def client(db_session):
    def _get_db():
        yield db_session

    app.dependency_overrides[get_db] = _get_db
    yield TestClient(app)
    app.dependency_overrides.pop(get_db, None)


def _team(db_session, name):
    t = Team(name=name)
    db_session.add(t)
    db_session.commit()
    return t


def _key(db_session, team, name="pipeline", scope="full"):
    raw = TeamAPIKey.generate_key()
    db_session.add(TeamAPIKey(team_id=team.id, key_name=name, key_hash=TeamAPIKey.hash_key(raw), scope=scope))
    db_session.commit()
    return raw


@pytest.fixture
def team(db_session):
    return _team(db_session, "Acme")


def _rows(db_session, team):
    db_session.expire_all()
    return db_session.query(IngestRejection).filter_by(team_id=team.id).all()


def _errors(client, key):
    return client.get("/api/v1/ingestion/errors", headers={"X-API-Key": key})


def test_a_bad_ingest_appears_in_the_log_with_its_reason_key_and_time(client, db_session, team):
    ingest_key = _key(db_session, team, name="agent-prod", scope="ingest")
    bad = {**GOOD, "cost_usd": -987654.5}

    resp = client.post("/api/v1/ingest/cost", json={"records": [GOOD, bad]}, headers={"X-API-Key": ingest_key})

    assert resp.status_code == 422
    [row] = _rows(db_session, team)
    assert row.endpoint == "POST /api/v1/ingest/cost"
    assert row.key_name == "agent-prod"
    assert row.api_key_id is not None
    assert row.rejected_count == 2  # a 422 refuses the whole request: neither record was saved
    assert row.reasons[0]["field"] == "records[1].cost_usd"
    assert "greater than 0" in row.reasons[0]["message"]
    assert row.created_at is not None

    items = _errors(client, _key(db_session, team, name="admin"))
    assert items.status_code == 200
    [item] = items.json()["items"]
    assert item["key_name"] == "agent-prod"
    assert item["reasons"] == [{"field": "records[1].cost_usd", "message": row.reasons[0]["message"]}]
    assert item["received_at"]


@pytest.mark.parametrize(
    "path, body",
    [
        ("cost", {"records": [{**GOOD, "gpu_type": "CUSTOMER-VALUE-" + "x" * 200}]}),
        ("cost", {"records": [{**GOOD, "provider": ["CUSTOMER-VALUE"]}]}),
        ("cost", {"records": [{**GOOD, "date": "CUSTOMER-VALUE"}]}),
        ("cost", {"records": [{**GOOD, "cost_usd": "CUSTOMER-VALUE"}]}),
        ("cost", {"records": "CUSTOMER-VALUE"}),
        ("cost", ["CUSTOMER-VALUE"]),
        (
            "usage",
            {"metrics": [{"timestamp": "CUSTOMER-VALUE", "gpu_hours": "CUSTOMER-VALUE", "tags": "CUSTOMER-VALUE"}]},
        ),
    ],
)
def test_submitted_values_are_never_stored_returned_or_printed(client, db_session, team, caplog, path, body):
    key = _key(db_session, team)
    resp = client.post(f"/api/v1/ingest/{path}", json=body, headers={"X-API-Key": key})

    assert resp.status_code == 422
    [row] = _rows(db_session, team)
    assert row.reasons
    log = _errors(client, _key(db_session, team, name="admin"))
    assert log.status_code == 200
    for text in (json.dumps(row.reasons), log.text, resp.text, caplog.text):
        assert "CUSTOMER-VALUE" not in text


def test_another_team_cannot_see_it(client, db_session, team):
    other = _team(db_session, "Other")
    client.post(
        "/api/v1/ingest/cost",
        json={"records": [{**GOOD, "cost_usd": -1}]},
        headers={"X-API-Key": _key(db_session, team)},
    )

    assert _errors(client, _key(db_session, other)).json()["items"] == []
    assert len(_errors(client, _key(db_session, team)).json()["items"]) == 1


def test_an_ingest_only_key_cannot_read_the_log(client, db_session, team):
    assert _errors(client, _key(db_session, team, scope="ingest")).status_code == 403


def test_unknown_or_missing_keys_log_nothing(client, db_session, team):
    bad = {"records": [{**GOOD, "cost_usd": -1}]}
    client.post("/api/v1/ingest/cost", json=bad, headers={"X-API-Key": "not-a-real-key"})
    client.post("/api/v1/ingest/cost", json=bad)
    assert db_session.query(IngestRejection).count() == 0


def test_an_accepted_request_logs_nothing(client, db_session, team):
    resp = client.post("/api/v1/ingest/cost", json={"records": [GOOD]}, headers={"X-API-Key": _key(db_session, team)})
    assert resp.status_code == 200
    assert _rows(db_session, team) == []


def test_refused_usage_is_logged_with_its_record_count(client, db_session, team):
    metrics = [
        {"timestamp": "2026-03-01T00:00:00Z", "provider": "aws", "gpu_type": "a100", "gpu_hours": 1},
        {"timestamp": "not-a-time", "provider": "aws", "gpu_type": "a100", "gpu_hours": 1},
        {"timestamp": "2026-03-01T01:00:00Z", "provider": "aws", "gpu_type": "a100", "gpu_hours": 1},
    ]
    client.post("/api/v1/ingest/usage", json={"metrics": metrics}, headers={"X-API-Key": _key(db_session, team)})
    [row] = _rows(db_session, team)
    assert row.endpoint == "POST /api/v1/ingest/usage"
    assert row.rejected_count == 3
    assert row.reasons[0]["field"] == "metrics[1].timestamp"


def test_malformed_json_is_logged_against_the_request_body(client, db_session, team):
    client.post(
        "/api/v1/ingest/cost",
        content=b'{"records": [',
        headers={"X-API-Key": _key(db_session, team), "Content-Type": "application/json"},
    )
    [row] = _rows(db_session, team)
    assert row.rejected_count == 0
    assert row.reasons[0]["field"] == "request body"


def test_records_refused_inside_ingestion_are_logged(client, db_session, team, monkeypatch):
    def partly_fails(self, records, team_id=None):
        return IngestionResult(
            total_records=3, inserted=2, updated=0, failed=1, errors=["Record 2: duplicate CUSTOMER-VALUE"]
        )

    monkeypatch.setattr(CostIngestionService, "ingest_cost_records", partly_fails)
    resp = client.post(
        "/api/v1/ingest/cost", json={"records": [GOOD, GOOD, GOOD]}, headers={"X-API-Key": _key(db_session, team)}
    )
    assert resp.status_code == 200
    [row] = _rows(db_session, team)
    assert row.rejected_count == 1
    assert row.reasons == [{"field": "records[1]", "message": ingest_rejections.NOT_SAVED_MESSAGE}]


def test_only_the_newest_entries_are_kept(client, db_session, team, monkeypatch):
    monkeypatch.setattr(ingest_rejections, "KEEP_PER_TEAM", 3)
    key = _key(db_session, team)
    for n in range(1, 6):
        client.post("/api/v1/ingest/cost", json={"records": [{**GOOD, "cost_usd": -n}] * n}, headers={"X-API-Key": key})
    counts = sorted(r.rejected_count for r in _rows(db_session, team))
    assert counts == [3, 4, 5]


def test_at_most_20_reasons_are_kept_per_request(client, db_session, team):
    client.post(
        "/api/v1/ingest/cost",
        json={"records": [{**GOOD, "cost_usd": -1}] * 30},
        headers={"X-API-Key": _key(db_session, team)},
    )
    [row] = _rows(db_session, team)
    assert row.rejected_count == 30
    assert len(row.reasons) == 20


def test_a_logging_failure_does_not_change_the_response(client, db_session, team, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("database is down")

    monkeypatch.setattr(ingest_rejections, "_team_key", broken)
    resp = client.post(
        "/api/v1/ingest/cost",
        json={"records": [{**GOOD, "cost_usd": -1}]},
        headers={"X-API-Key": _key(db_session, team)},
    )
    assert resp.status_code == 422
    assert resp.json()["error"] == "Validation error"


def test_a_non_positive_cost_is_a_422_with_its_reason_not_a_500(client, db_session, team):
    # Before HLX-083 the error context's Decimal broke the 422 response and the client got a bare 500
    resp = client.post(
        "/api/v1/ingest/cost",
        json={"records": [{**GOOD, "cost_usd": 0}]},
        headers={"X-API-Key": _key(db_session, team)},
    )
    assert resp.status_code == 422
    [detail] = resp.json()["details"]
    assert detail["loc"] == ["body", "records", 0, "cost_usd"]
    assert detail["ctx"] == {"gt": 0.0}


@pytest.mark.parametrize("role, status", [("VIEWER", 403), ("MEMBER", 403), ("ADMIN", 200), ("OWNER", 200)])
def test_only_owners_and_admins_can_read_the_log_when_signed_in(client, db_session, team, role, status):
    from app.auth.deps import get_current_user_optional
    from app.models.team_member import TeamMember, TeamRole
    from app.models.user import User

    if not hasattr(TeamRole, role):
        pytest.skip(f"no {role} role")
    user = User(email=f"{role.lower()}@example.com", hashed_password="x", is_active=True)
    db_session.add(user)
    db_session.commit()
    db_session.add(TeamMember(team_id=team.id, user_id=user.id, role=getattr(TeamRole, role)))
    db_session.commit()

    app.dependency_overrides[get_current_user_optional] = lambda: user
    try:
        resp = client.get("/api/v1/ingestion/errors")
    finally:
        app.dependency_overrides.pop(get_current_user_optional, None)
    assert resp.status_code == status


def test_database_errors_never_put_sql_or_values_in_the_log(client, db_session, team, monkeypatch):
    raw = (
        "Record 1: (psycopg2.errors.StringDataRightTruncation) value too long\n"
        "[SQL: INSERT INTO cost_snapshots (gpu_type) VALUES (%(gpu_type)s)]\n"
        "[parameters: {'gpu_type': 'CUSTOMER-SECRET-VALUE'}]"
    )

    def db_fails(self, records, team_id=None):
        return IngestionResult(total_records=1, inserted=0, updated=0, failed=1, errors=[raw])

    monkeypatch.setattr(CostIngestionService, "ingest_cost_records", db_fails)
    client.post("/api/v1/ingest/cost", json={"records": [GOOD]}, headers={"X-API-Key": _key(db_session, team)})
    [row] = _rows(db_session, team)
    assert row.reasons == [{"field": "records[0]", "message": ingest_rejections.NOT_SAVED_MESSAGE}]
    assert "CUSTOMER-SECRET-VALUE" not in json.dumps(row.reasons)


@pytest.mark.parametrize("state", ["inactive", "expired"])
def test_inactive_or_expired_keys_log_nothing(client, db_session, team, state):
    from datetime import datetime, timedelta, timezone

    raw = _key(db_session, team)
    key = db_session.query(TeamAPIKey).filter_by(key_hash=TeamAPIKey.hash_key(raw)).one()
    if state == "inactive":
        key.is_active = False
    else:
        key.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
    db_session.commit()

    client.post("/api/v1/ingest/cost", json={"records": [{**GOOD, "cost_usd": -1}]}, headers={"X-API-Key": raw})
    assert _rows(db_session, team) == []


def test_a_field_path_is_cut_to_a_fixed_length():
    from app.services.ingest_rejections import MAX_FIELD, reasons_from_validation

    reasons = reasons_from_validation([{"type": "extra_forbidden", "loc": ("body", "k" * 5000), "msg": "Not allowed"}])
    assert len(reasons[0]["field"]) == MAX_FIELD
