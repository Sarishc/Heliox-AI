"""What only PostgreSQL shows: missing defaults, one bad row cancelling an upload, zones other than UTC."""

import uuid
from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest

from app.models.cost import CostSnapshot
from app.models.team_api_key import TeamAPIKey
from app.models.team_invite import TeamInvite, hash_invite_token


@pytest.fixture
def owner(pg_api):
    client = pg_api.signed_in("owner")
    value = f"key-{uuid.uuid4().hex}"
    with pg_api.session() as db:
        db.add(TeamAPIKey(team_id=UUID(client.team_id), key_name="ci", key_hash=TeamAPIKey.hash_key(value)))
        db.commit()
    client.key = {"X-API-Key": value}
    return client


def test_experiments_and_business_metrics_are_saved(pg_api, owner):
    experiment = {
        "name": "spot",
        "baseline_policy": "on-demand",
        "optimized_policy": "spot",
        "start_date": "2026-05-01",
        "end_date": "2026-05-08",
    }
    created = pg_api.anonymous().post("/api/v1/experiments", json=experiment, headers=owner.key)
    assert created.status_code == 201, created.text

    metrics = {"metrics": [{"date": "2026-05-01", "revenue_usd": 100, "active_users": 5, "requests": 10}]}
    saved = owner.post("/api/v1/analytics/business-metrics", json=metrics)
    assert saved.status_code == 200, saved.text


def test_one_refused_cost_row_does_not_cancel_the_others(pg_api, owner):
    def row(gpu_type, cost):
        return {"date": "2026-05-01", "provider": "aws", "gpu_type": gpu_type, "cost_usd": cost}

    response = pg_api.anonymous().post(
        "/api/v1/ingest/cost",
        json={"records": [row("a100", 10), row("v100", 10**11), row("h100", 20)]},  # more than the column holds
        headers=owner.key,
    )
    assert response.status_code == 200, response.text
    with pg_api.session() as db:
        saved = db.query(CostSnapshot).filter(CostSnapshot.team_id == UUID(owner.team_id)).all()
    assert sorted(snapshot.gpu_type for snapshot in saved) == ["a100", "h100"]

    result = response.json()["result"]
    assert (result["inserted"], result["failed"]) == (2, 1)
    assert result["errors"] == ["Record 2: the database could not store this record"]


def test_invite_lasts_until_its_expiry_whatever_the_database_zone(pg_api, owner):
    """The test database is in Los Angeles: reading its answer as UTC ended invites seven hours early."""
    for minutes, expected in ((60, 200), (-1, 404)):
        token = uuid.uuid4().hex
        with pg_api.session() as db:
            db.add(
                TeamInvite(
                    team_id=UUID(owner.team_id),
                    email="new@acme-ml.dev",
                    token_hash=hash_invite_token(token),
                    expires_at=datetime.now(timezone.utc) + timedelta(minutes=minutes),
                )
            )
            db.commit()
        assert pg_api.anonymous().get(f"/api/v1/invite/{token}").status_code == expected
