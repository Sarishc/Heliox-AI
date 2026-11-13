"""
API behaviour that only shows up on real PostgreSQL.

Each test here failed against a migrated Postgres 15 database before its fix: SQLite accepts
unknown enum values and mixed naive/aware datetimes, so the SQLite suite could not see them.
"""

from datetime import date, timedelta


def test_billing_plan_loads_for_a_new_team(pg_api):
    client = pg_api.signed_in("billing")
    response = client.get("/api/v1/billing/plan")
    assert response.status_code == 200, response.text
    assert response.json()["plan"]


def test_owner_can_set_the_team_budget(pg_api):
    client = pg_api.signed_in("budget")
    response = client.put(f"/api/v1/teams/{client.team_id}/budget", json={"monthly_budget_usd": 20000})
    assert response.status_code == 200, response.text
    assert float(response.json()["monthly_budget_usd"]) == 20000.0
    assert float(client.get(f"/api/v1/teams/{client.team_id}").json()["monthly_budget_usd"]) == 20000.0


def test_share_link_opens_without_a_session(pg_api):
    client = pg_api.signed_in("share")
    end = date.today()
    report = client.post(
        "/api/v1/reports",
        json={"name": "Weekly GPU", "config": {"start_date": str(end - timedelta(days=7)), "end_date": str(end)}},
    )
    assert report.status_code == 201, report.text
    share = client.post(f"/api/v1/reports/{report.json()['id']}/share", json={"expires_in_days": 7})
    assert share.status_code == 201, share.text
    token = share.json()["share_url"].rsplit("/", 1)[-1]

    opened = pg_api.anonymous().get(f"/share/{token}")
    assert opened.status_code == 200, opened.text
    assert opened.json()["name"] == "Weekly GPU"


def test_failed_field_validator_is_a_422_not_a_500(pg_api):
    client = pg_api.signed_in("validator")
    response = client.post(
        "/api/v1/alerts/email",
        json={"team_id": client.team_id, "enable_email": True, "email_recipients": "not-an-email"},
    )
    assert response.status_code == 422, response.text
    assert response.json()["details"]


def test_job_times_are_stored_in_utc_whatever_the_database_zone(pg_api):
    client = pg_api.signed_in("jobs")
    created = client.post(
        "/api/v1/jobs/",
        json={
            "job_id": "tz-job",
            "model_name": "llama-3-8b",
            "team_id": client.team_id,
            "provider": "aws",
            "gpu_type": "a100",
            "start_time": "2026-03-10T22:00:00Z",
            "end_time": "2026-03-11T04:00:00+00:00",
            "status": "completed",
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["start_time"].startswith("2026-03-10T22:00:00")
    assert body["end_time"].startswith("2026-03-11T04:00:00")


def _welcome(client, name):
    return client.post(
        "/api/v1/onboarding/welcome",
        json={"team_name": name, "api_key_name": "Agent key", "monthly_budget_usd": 25000},
    )


def test_onboarding_sets_up_the_team_the_user_already_has(pg_api):
    """Signup creates the user's team; onboarding must finish that team, not add a second one."""
    import uuid

    client = pg_api.signed_in("onboard")
    name = f"Acme ML {uuid.uuid4().hex[:8]}"
    welcome = _welcome(client, name)
    assert welcome.status_code == 201, welcome.text
    assert welcome.json()["team_id"] == client.team_id

    teams = client.get("/api/v1/teams/").json()
    assert [(t["name"], float(t["monthly_budget_usd"])) for t in teams] == [(name, 25000.0)]
    assert client.get("/api/v1/onboarding/status").json()["has_api_key"] is True

    # Data sent with the onboarding key shows up for the signed-in user
    day = str(date.today() - timedelta(days=1))
    sent = pg_api.anonymous().post(
        "/api/v1/ingest/cost",
        headers={"X-API-Key": welcome.json()["api_key"]},
        json={"records": [{"date": day, "provider": "aws", "gpu_type": "a100", "cost_usd": 1234.5}]},
    )
    assert sent.status_code == 200, sent.text
    total = client.get("/api/v1/costs/total", params={"start_date": day, "end_date": day})
    assert total.json()["total_cost_usd"] == 1234.5


def test_repeating_onboarding_does_not_add_teams_or_keys(pg_api):
    import uuid

    client = pg_api.signed_in("onboard-twice")
    name = f"Acme ML {uuid.uuid4().hex[:8]}"
    assert _welcome(client, name).status_code == 201
    again = _welcome(client, name)
    assert again.status_code == 409, again.text
    assert len(client.get("/api/v1/teams/").json()) == 1
    assert len(client.get(f"/api/v1/teams/{client.team_id}/api-keys").json()) == 1
