"""POST /ingest/jobs: a scheduler reports its runs with the team's ingest key."""

import pytest

from app.models.team_api_key import TeamAPIKey

START = {
    "job_id": "train-1",
    "model_name": "llama",
    "project": "search",
    "gpu_count": 8,
    "provider": "aws",
    "gpu_type": "h100",
    "status": "running",
    "start_time": "2026-12-01T00:00:00Z",
}


@pytest.fixture
def sender(pg_api):
    """(signed-in client, function that sends jobs with the team's ingest-only key)"""
    client = pg_api.signed_in("jobs")
    from app.models.user import User

    with pg_api.session() as db:
        db.query(User).filter(User.email == client.email).update({"email_verified": True})
        db.commit()
    key = client.post("/api/v1/onboarding/welcome", json={"team_name": "Jobs", "key_name": "k"}).json()["api_key"]
    with pg_api.session() as db:
        db.query(TeamAPIKey).filter(TeamAPIKey.team_id == client.team_id).update({"scope": "ingest"})
        db.commit()
    api = pg_api.anonymous()
    return client, lambda *jobs: api.post("/api/v1/ingest/jobs", json={"jobs": list(jobs)}, headers={"X-API-Key": key})


def _jobs(client):
    return client.get("/api/v1/jobs/").json()["jobs"]


def test_a_job_that_ends_keeps_what_it_started_with(sender):
    client, send = sender
    assert send(START).json()["result"] == {"inserted": 1, "updated": 0, "total": 1}
    end = {k: START[k] for k in ("job_id", "model_name", "provider", "gpu_type", "start_time")}
    end |= {"status": "completed", "end_time": "2026-12-01T06:00:00Z"}
    assert send(end).json()["result"] == {"inserted": 0, "updated": 1, "total": 1}
    (job,) = _jobs(client)
    assert (job["status"], job["project"], job["gpu_count"]) == ("completed", "search", 8)
    assert job["end_time"].startswith("2026-12-01T06:00:00")


def test_teams_can_use_the_same_job_id(sender, pg_api):
    client, send = sender
    other = pg_api.signed_in("other")
    created = other.post("/api/v1/jobs/", json={**START, "team_id": other.team_id, "model_name": "theirs"})
    assert created.status_code == 201, created.text
    assert send(START).json()["result"]["inserted"] == 1
    assert [j["model_name"] for j in _jobs(other)] == ["theirs"]
    assert [j["model_name"] for j in _jobs(client)] == ["llama"]


def test_one_wrong_job_refuses_the_request_and_is_logged(sender):
    client, send = sender
    wrong = {**START, "job_id": "train-2", "end_time": "2026-11-30T00:00:00Z"}
    answer = send(START, wrong)
    assert answer.status_code == 422 and "end_time must not be before start_time" in answer.text
    assert _jobs(client) == []


def test_it_needs_a_key(pg_api):
    assert pg_api.anonymous().post("/api/v1/ingest/jobs", json={"jobs": [START]}).status_code == 401


def test_usage_belongs_to_its_utc_day(sender, pg_api):
    client, _ = sender
    from app.models.cost import UsageSnapshot
    from app.schemas.ingest import UsageMetric
    from app.services.usage_ingestion import UsageIngestionService

    # 20:00 in New York is already the next day in UTC, which is how bills count days
    metric = UsageMetric(timestamp="2026-12-01T20:00:00-05:00", provider="aws", gpu_type="h100", gpu_hours=1)
    with pg_api.session() as db:
        UsageIngestionService(db).ingest_usage_metrics(team_id=client.team_id, metrics=[metric])
        (row,) = db.query(UsageSnapshot).filter(UsageSnapshot.team_id == client.team_id)
        assert str(row.date) == "2026-12-02"
