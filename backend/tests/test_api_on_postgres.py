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


def _team_state(client):
    team = client.get(f"/api/v1/teams/{client.team_id}").json()
    keys = client.get(f"/api/v1/teams/{client.team_id}/api-keys").json()
    return team["name"], team["monthly_budget_usd"], len(keys)


def test_onboarding_allows_another_customers_team_name(pg_api):
    """HLX-054: names are per owner, so another customer's name is neither refused nor revealed."""
    import uuid

    first = pg_api.signed_in("first-name")
    shared = f"Shared {uuid.uuid4().hex[:8]}"
    assert _welcome(first, shared).status_code == 201
    second = pg_api.signed_in("same-name")
    res = _welcome(second, shared)
    assert res.status_code == 201, res.text


def test_onboarding_refuses_a_reserved_name_without_changing_anything(pg_api):
    client = pg_api.signed_in("reserved-name")
    before = _team_state(client)
    refused = _welcome(client, "Acme ML Platform")
    assert refused.status_code == 400, refused.text
    assert _team_state(client) == before


def test_onboarding_conflict_leaves_name_and_budget_alone(pg_api):
    import uuid

    client = pg_api.signed_in("conflict")
    assert _welcome(client, f"First {uuid.uuid4().hex[:8]}").status_code == 201
    before = _team_state(client)
    again = client.post(
        "/api/v1/onboarding/welcome",
        json={"team_name": f"Second {uuid.uuid4().hex[:8]}", "api_key_name": "k", "monthly_budget_usd": 1},
    )
    assert again.status_code == 409, again.text
    assert _team_state(client) == before


def test_onboarding_needs_an_owner_or_admin(pg_api):
    import uuid

    from app.models.team_member import TeamMember, TeamRole

    client = pg_api.signed_in("viewer")
    before = _team_state(client)
    with pg_api.session() as db:
        member = db.query(TeamMember).filter(TeamMember.team_id == client.team_id).one()
        member.role = TeamRole.VIEWER
        db.commit()
    refused = _welcome(client, f"Viewer {uuid.uuid4().hex[:8]}")
    assert refused.status_code == 403, refused.text
    with pg_api.session() as db:
        member = db.query(TeamMember).filter(TeamMember.team_id == client.team_id).one()
        member.role = TeamRole.OWNER
        db.commit()
    assert _team_state(client) == before


def test_concurrent_onboarding_mints_one_key(pg_api):
    import uuid
    from concurrent.futures import ThreadPoolExecutor

    client = pg_api.signed_in("double-click")
    twin = pg_api.anonymous()
    twin.cookies.update(client.cookies)
    name = f"Race {uuid.uuid4().hex[:8]}"
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(pool.map(lambda c: _welcome(c, name).status_code, [client, twin]))
    assert codes == [201, 409], codes
    assert _team_state(client)[2] == 1


def _team_with_resources(pg_api):
    """10 days of A100 with agent data, 10 days of L4 with none, and a cheaper A100 period before."""
    import uuid

    client = pg_api.signed_in("resources")
    key = _welcome(client, f"Res {uuid.uuid4().hex[:8]}").json()["api_key"]
    end = date.today() - timedelta(days=1)
    current = [end - timedelta(days=i) for i in range(10)]
    previous = [end - timedelta(days=10 + i) for i in range(10)]
    records = (
        [{"date": str(d), "provider": "aws", "gpu_type": "a100", "cost_usd": 1000} for d in current]
        + [{"date": str(d), "provider": "gcp", "gpu_type": "l4", "cost_usd": 200} for d in current]
        + [{"date": str(d), "provider": "aws", "gpu_type": "a100", "cost_usd": 500} for d in previous]
    )
    metrics = [
        {
            "timestamp": f"{d}T12:00:00Z",
            "provider": "aws",
            "gpu_type": "a100",
            "gpu_hours": 10,
            "allocated_gpu_hours": 24,
        }
        for d in current
    ]
    ingest = pg_api.anonymous()
    assert ingest.post("/api/v1/ingest/cost", headers={"X-API-Key": key}, json={"records": records}).status_code == 200
    assert ingest.post("/api/v1/ingest/usage", headers={"X-API-Key": key}, json={"metrics": metrics}).status_code == 200
    return client, current[-1], end


def test_resource_breakdown_matches_a_hand_calculation(pg_api):
    client, start, end = _team_with_resources(pg_api)
    response = client.get("/api/v1/costs/resources", params={"start_date": str(start), "end_date": str(end)})
    assert response.status_code == 200, response.text
    body = response.json()

    a100, l4 = body["resources"]
    assert (a100["provider"], a100["gpu_type"], a100["cost_usd"]) == ("aws", "a100", 10000.0)
    assert a100["previous_cost_usd"] == 5000.0 and a100["change_percent"] == 100.0
    assert a100["allocated_gpu_hours"] == 240.0 and a100["busy_gpu_hours"] == 100.0
    assert a100["utilization_percent"] == 41.7
    assert a100["idle_waste_usd"] == round(10000 * 14 / 24, 2)

    # Billing data alone says nothing about utilisation: no agent data means "unknown", not 0 or 100
    assert (l4["gpu_type"], l4["cost_usd"], l4["previous_cost_usd"]) == ("l4", 2000.0, 0.0)
    assert l4["change_percent"] is None and l4["utilization_percent"] is None
    assert l4["allocated_gpu_hours"] is None

    summary = body["summary"]
    assert summary["total_cost_usd"] == 12000.0 and summary["previous_total_cost_usd"] == 5000.0
    assert summary["change_percent"] == 140.0
    assert summary["cost_per_allocated_gpu_hour_usd"] == round(10000 / 240, 2)
    assert summary["resource_count"] == 2


def test_top_models_reports_measured_utilisation_not_cost_share(pg_api):
    client, _, _ = _team_with_resources(pg_api)
    rows = {row["model"]: row for row in client.get("/api/v1/costs/top-models").json()}
    assert rows["a100"]["utilizationPercent"] == 41.7
    assert rows["l4"]["utilizationPercent"] is None
    assert rows["a100"]["hours"] == 240.0 and rows["l4"]["hours"] is None


_RANGE = "start_date=2026-01-01&end_date=2026-01-31"
SESSION_READS = [
    ("get", "/api/v1/schedule/forecast?allow_empty=true", None),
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
        if response.status_code != 200:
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


def test_a_new_team_is_told_how_much_history_a_forecast_needs(pg_api):
    """HLX-077: the pages say "needs 7 days, you have 0" from these fields."""
    client = pg_api.signed_in("nohistory")
    for path in ("/api/v1/forecast/spend", "/api/v1/schedule/forecast"):
        body = client.get(f"{path}?allow_empty=true").json()
        assert (body["days_found"], body["days_needed"]) == (0, 7), path
        assert client.get(path).status_code == 400, path
