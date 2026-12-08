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


def test_expired_share_link_is_404(pg_api):
    from datetime import datetime, timezone

    from app.models.reporting import ReportShareLink

    client = pg_api.signed_in("share-expired")
    end = date.today()
    report = client.post(
        "/api/v1/reports",
        json={"name": "Old", "config": {"start_date": str(end - timedelta(days=7)), "end_date": str(end)}},
    )
    share = client.post(f"/api/v1/reports/{report.json()['id']}/share", json={"expires_in_days": 7})
    token = share.json()["share_url"].rsplit("/", 1)[-1]
    with pg_api.session() as db:
        link = db.query(ReportShareLink).filter(ReportShareLink.report_id == report.json()["id"]).one()
        link.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    assert pg_api.anonymous().get(f"/share/{token}").status_code == 404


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


_RANGE = "start_date=2026-01-01&end_date=2026-01-31"
SESSION_READS = [
    ("get", "/api/v1/schedule/forecast", None),
    ("get", "/api/v1/plugins", None),
    ("get", f"/api/v1/usage/summary?{_RANGE}", None),
    ("get", f"/api/v1/usage/total?{_RANGE}", None),
    ("get", "/api/v1/usage/", None),
    ("get", "/api/v1/inference/summary", None),
    ("get", "/api/v1/inference/models", None),
    ("get", "/api/v1/inference/cost-per-request", None),
    ("post", "/api/v1/assistant/query", {"question": "What was my total GPU spend last month?"}),
]


def test_dashboard_endpoints_accept_a_signed_in_session(pg_api):
    """The web app authenticates with the session cookie; a 401 here logs the user out."""
    client = pg_api.signed_in("session")
    failed = []
    for method, path, body in SESSION_READS:
        response = client.request(method, path, json=body)
        ok = response.status_code == 200
        # A new team has no history: the forecast answers with a 400 explaining that, past auth.
        if path.startswith("/api/v1/schedule/forecast"):
            ok = response.status_code == 200 or (response.status_code == 400 and "historical data" in response.text)
        if not ok:
            failed.append((path, response.status_code, response.text[:120]))
    assert failed == []


def test_dashboard_endpoints_still_require_authentication(pg_api):
    anonymous = pg_api.anonymous()
    for method, path, body in SESSION_READS:
        assert anonymous.request(method, path, json=body).status_code == 401, path


def test_ingest_only_key_still_cannot_read_dashboard_endpoints(pg_api):
    """Accepting a session must not let an ingest-only key fall through to a read."""
    owner = pg_api.signed_in("ingestkey")
    created = owner.post(
        f"/api/v1/teams/{owner.team_id}/api-keys",
        json={"team_id": owner.team_id, "key_name": "agent", "scope": "ingest"},
    )
    assert created.status_code == 200, created.text
    key = created.json()["api_key"]
    keyed = pg_api.anonymous()
    for method, path, body in SESSION_READS:
        response = keyed.request(method, path, json=body, headers={"X-API-Key": key})
        assert response.status_code == 403, (path, response.status_code, response.text[:120])


def test_session_cannot_create_experiments(pg_api):
    """Experiment results are readable with a session; creating one still needs an API key."""
    client = pg_api.signed_in("experiments")
    today = date.today()
    response = client.post(
        "/api/v1/experiments",
        json={
            "name": "session write",
            "baseline_policy": "fifo",
            "optimized_policy": "packed",
            "start_date": str(today),
            "end_date": str(today + timedelta(days=7)),
        },
    )
    assert response.status_code == 401, response.text
