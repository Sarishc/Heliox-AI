"""HLX-075: onboarding tells the user when their first data has arrived.

Runs the real app on a scratch PostgreSQL database: sign up, finish onboarding to get the key,
send cost and usage data with it, and watch /onboarding/status change.
"""

import time
import uuid
from datetime import date, timedelta


def _welcome(client):
    res = client.post(
        "/api/v1/onboarding/welcome",
        json={"team_name": f"Data team {uuid.uuid4().hex[:8]}", "api_key_name": "agent"},
    )
    assert res.status_code in (200, 201), res.text
    return res.json()["api_key"]


def _status(client):
    res = client.get("/api/v1/onboarding/status")
    assert res.status_code == 200, res.text
    return res.json()


def _send_cost(pg_api, key, days):
    records = [
        {"date": str(date.today() - timedelta(days=i + 1)), "provider": "aws", "gpu_type": "a100", "cost_usd": 100.0}
        for i in range(days)
    ]
    res = pg_api.anonymous().post("/api/v1/ingest/cost", headers={"X-API-Key": key}, json={"records": records})
    assert res.status_code == 200, res.text


def test_status_reports_no_data_until_the_first_record_arrives(pg_api):
    client = pg_api.signed_in("first-data")
    key = _welcome(client)

    before = _status(client)
    assert before["has_data"] is False
    assert before["first_data_at"] is None
    assert before["last_data_at"] is None
    assert before["cost_days"] == 0

    _send_cost(pg_api, key, days=3)

    after = _status(client)
    assert after["has_data"] is True
    assert after["first_data_at"] is not None
    assert after["last_data_at"] is not None
    assert after["first_data_at"] <= after["last_data_at"]
    assert after["cost_days"] == 3


def test_resending_the_same_days_does_not_add_days(pg_api):
    client = pg_api.signed_in("resend")
    key = _welcome(client)
    _send_cost(pg_api, key, days=3)
    before = _status(client)

    time.sleep(0.05)  # now() is per transaction; make the re-send's timestamp strictly later
    _send_cost(pg_api, key, days=3)  # idempotent re-post of the same days

    again = _status(client)
    assert again["cost_days"] == 3
    assert again["first_data_at"] == before["first_data_at"]
    assert again["last_data_at"] > before["last_data_at"]  # ON CONFLICT refreshes updated_at


def test_usage_data_alone_counts_as_data_received(pg_api):
    client = pg_api.signed_in("usage-only")
    key = _welcome(client)
    res = pg_api.anonymous().post(
        "/api/v1/ingest/usage",
        headers={"X-API-Key": key},
        json={
            "metrics": [
                {
                    "timestamp": f"{date.today() - timedelta(days=1)}T12:00:00Z",
                    "provider": "aws",
                    "gpu_type": "a100",
                    "gpu_hours": 4.0,
                    "allocated_gpu_hours": 8.0,
                }
            ]
        },
    )
    assert res.status_code == 200, res.text

    status = _status(client)
    assert status["has_data"] is True
    assert status["first_data_at"] is not None
    assert status["cost_days"] == 0


def test_another_teams_data_does_not_count(pg_api):
    sender = pg_api.signed_in("sender")
    _send_cost(pg_api, _welcome(sender), days=2)

    other = pg_api.signed_in("other")
    _welcome(other)
    status = _status(other)
    assert status["has_data"] is False
    assert status["cost_days"] == 0
