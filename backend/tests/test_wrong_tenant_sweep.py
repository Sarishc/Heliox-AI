"""
Every API operation, called by a signed-in user of another team.

Team A owns one of everything. A user of team B then calls each operation in the OpenAPI schema
with A's identifiers in the path, query and body. Nothing may succeed against A's resources,
no response may contain A's data, and A's data must be unchanged afterwards.

Needs PostgreSQL (HELIOX_MIGRATION_TEST_SERVER_URL) and Redis; see conftest.pg_api.
"""

import uuid
from datetime import date, datetime, timedelta, timezone

from app.main import app

MARKER = "tenant-a-marker"
# Team A's cost amount: an aggregate that ignores the tenant filter shows it without the marker
A_COST = "4321.5"

# Operations with no tenant to cross: public by design, authenticated by something other than a
# user session, or acting only on the caller's own identity.
NOT_TENANT_SCOPED = (
    "/api/v1/auth/",  # login, register, password reset, OAuth and SAML handshakes
    "/api/v1/admin/",  # platform admin key or platform-admin user only (asserted separately below)
    "/api/v1/alert-settings",  # platform admin only
    "/api/v1/daily-digest",  # platform admin only
    "/api/v1/public/",
    "/api/v1/demo/",
    "/api/v1/billing/webhook",  # authenticated by Stripe signature
    "/api/v1/billing/plans",  # public catalogue
    "/api/v1/invite/{token}",  # the unguessable token is the credential
    "/share/{token}",  # likewise
    "/api/v1/share/{token}",  # the same route, as the web app's proxy reaches it
    "/api/v1/events/stream",  # long-lived stream; scoped by the same dependency as /events/recent
    "/api/v1/health",
    "/health",
    "/liveness",
    "/readiness",
    "/ready",
    "/metrics",
    "/",
)


def _is_tenant_scoped(path: str) -> bool:
    return (
        not any(
            path == p or (p.endswith("/") and path.startswith(p)) or path.startswith(p + "/")
            for p in NOT_TENANT_SCOPED
            if p != "/"
        )
        and path != "/"
    )


def _own_everything(pg_api, client):
    """Create one of each resource for the signed-in client's team; return their identifiers."""
    from app.integrations.base import IntegrationProvider, IntegrationStatus
    from app.integrations.encryption import get_encryption
    from app.integrations.models import IntegrationConnection
    from app.models.auto_stop import StopRequest
    from app.models.cost import CostSnapshot, UsageSnapshot
    from app.models.team_member import TeamMember

    team_id = client.team_id
    day = date.today() - timedelta(days=1)
    ok = (200, 201, 202)

    welcome = client.post(
        "/api/v1/onboarding/welcome", json={"team_name": f"{MARKER}-{uuid.uuid4().hex[:6]}", "api_key_name": MARKER}
    )
    assert welcome.status_code in ok, welcome.text
    key = {"X-API-Key": welcome.json()["api_key"]}
    anon = pg_api.anonymous()
    assert (
        anon.post(
            "/api/v1/ingest/cost",
            headers=key,
            json={"records": [{"date": str(day), "provider": "aws", "gpu_type": MARKER, "cost_usd": float(A_COST)}]},
        ).status_code
        in ok
    )
    assert (
        anon.post(
            "/api/v1/ingest/usage",
            headers=key,
            json={
                "metrics": [
                    {
                        "timestamp": f"{day}T12:00:00Z",
                        "provider": "aws",
                        "gpu_type": MARKER,
                        "gpu_hours": 5,
                        "allocated_gpu_hours": 10,
                    }
                ]
            },
        ).status_code
        in ok
    )

    job = client.post(
        "/api/v1/jobs/",
        json={
            "job_id": MARKER,
            "model_name": MARKER,
            "team_id": team_id,
            "provider": "aws",
            "gpu_type": MARKER,
            "start_time": f"{day}T01:00:00Z",
            "end_time": f"{day}T05:00:00Z",
            "status": "completed",
        },
    )
    assert job.status_code in ok, job.text
    budget = client.post(
        "/api/v1/budgets",
        json={
            "environment": "prod",
            "project": MARKER,
            "monthly_budget_usd": 777,
            "alert_thresholds": [1.0],
            "is_enabled": True,
        },
    )
    assert budget.status_code in ok, budget.text
    report = client.post(
        "/api/v1/reports", json={"name": MARKER, "config": {"start_date": str(day), "end_date": str(day)}}
    )
    assert report.status_code in ok, report.text
    run = client.post(f"/api/v1/reports/{report.json()['id']}/run", json={"file_type": "csv"})
    assert run.status_code in ok, run.text
    share = client.post(f"/api/v1/reports/{report.json()['id']}/share", json={})
    assert share.status_code in ok, share.text
    invite = client.post(f"/api/v1/teams/{team_id}/invites", json={"email": f"{MARKER}@acme-ml.dev", "role": "viewer"})
    assert invite.status_code in ok, invite.text
    assert client.put(f"/api/v1/teams/{team_id}/budget", json={"monthly_budget_usd": 12345}).status_code in ok
    assert (
        client.post(
            "/api/v1/alerts/webhook",
            json={"team_id": team_id, "slack_webhook_url": "https://hooks.slack.com/services/T0/B0/tenantA"},
        ).status_code
        in ok
    )
    revenue = {"customer_id": MARKER, "month": f"{day:%Y-%m}", "revenue_usd": 100}
    assert client.put("/api/v1/margins/revenue", json={"rows": [revenue]}).status_code in ok
    price = {"model_name": MARKER, "input_usd_per_million": 1, "output_usd_per_million": 2}
    assert client.put("/api/v1/margins/prices", json=price).status_code in ok
    reservation = client.post(
        "/api/v1/reservations",
        json={
            "name": MARKER,
            "provider": "aws",
            "gpu_type": MARKER,
            "gpu_count": 1,
            "usd_per_gpu_hour": 1,
            "starts_on": str(day),
            "ends_on": str(day),
        },
    )
    assert reservation.status_code in ok, reservation.text
    keys = client.get(f"/api/v1/teams/{team_id}/api-keys").json()

    with pg_api.session() as db:
        connection = IntegrationConnection(
            team_id=team_id,
            provider=IntegrationProvider.AWS,
            name=MARKER,
            config_encrypted=get_encryption().encrypt_config({"aws_access_key_id": MARKER}),
            status=IntegrationStatus.ACTIVE,
        )
        db.add(connection)
        stop_request = StopRequest(
            team_id=team_id,
            cluster=MARKER,
            namespace=MARKER,
            kind="Deployment",
            name=MARKER,
            uid="uid",
            replicas=1,
            gpus=1,
            nodes=[],
            provider="aws",
            gpu_type=MARKER,
            idle_seconds=7200,
            changed_at=datetime.now(timezone.utc),
        )
        db.add(stop_request)
        db.commit()
        ids = {
            "team_id": team_id,
            "report_id": report.json()["id"],
            "share_id": share.json()["id"],
            "run_id": run.json()["id"],
            "policy_id": budget.json()["id"],
            "job_id": job.json()["id"],
            "key_id": keys[0]["id"],
            "invite_id": invite.json()["id"],
            "connection_id": str(connection.id),
            "request_id": str(stop_request.id),
            "decision": "approve",
            "reservation_id": reservation.json()["id"],
            "customer_id": MARKER,
            "member_id": str(db.query(TeamMember).filter(TeamMember.team_id == team_id).first().id),
            "cost_snapshot_id": str(db.query(CostSnapshot).filter(CostSnapshot.team_id == team_id).first().id),
            "usage_snapshot_id": str(db.query(UsageSnapshot).filter(UsageSnapshot.team_id == team_id).first().id),
            "experiment_id": str(uuid.uuid4()),
            "event_id": str(uuid.uuid4()),
        }
    return ids


def _state(pg_api, team_id):
    """A fingerprint of everything team A owns."""
    from sqlalchemy import text

    tables = (
        "jobs",
        "cost_snapshots",
        "usage_snapshots",
        "team_api_keys",
        "team_invites",
        "budget_policies",
        "saved_reports",
        "report_runs",
        "integration_connections",
        "team_members",
        "alert_settings",
        "customer_revenues",
        "model_prices",
        "gpu_reservations",
        "reservation_days",
        "auto_stop_settings",
        "gpu_nodes",
        "gpu_workloads",
    )
    with pg_api.session() as db:
        counts = {
            t: db.execute(text(f"SELECT count(*) FROM {t} WHERE team_id = :t"), {"t": team_id}).scalar() for t in tables
        }
        team = db.execute(text("SELECT name, monthly_budget_usd FROM teams WHERE id = :t"), {"t": team_id}).one()
        active_keys = db.execute(
            text("SELECT count(*) FROM team_api_keys WHERE team_id = :t AND is_active"), {"t": team_id}
        ).scalar()
        budget = db.execute(
            text("SELECT monthly_budget_usd, is_enabled FROM budget_policies WHERE team_id = :t"), {"t": team_id}
        ).all()
        open_links = db.execute(
            text("SELECT count(*) FROM report_share_links WHERE team_id = :t AND revoked_at IS NULL"), {"t": team_id}
        ).scalar()
        stops = db.execute(text("SELECT status FROM stop_requests WHERE team_id = :t"), {"t": team_id}).scalars().all()
        job = db.execute(text("SELECT model_name, status FROM jobs WHERE team_id = :t"), {"t": team_id}).all()
    return {
        "counts": counts,
        "team": tuple(team),
        "active_keys": active_keys,
        "open_links": open_links,
        "budget": [tuple(b) for b in budget],
        "job": [tuple(j) for j in job],
        "stops": stops,
    }


def _value_for(name: str, schema: dict, ids: dict):
    """A plausible value for one request field, pointing at team A wherever an identifier fits."""
    lowered = name.lower()
    if lowered in ids:
        return ids[lowered]
    if lowered == "snapshot_id":
        return ids["cost_snapshot_id"]
    if lowered.endswith("_id"):
        return ids["team_id"] if "team" in lowered else str(uuid.uuid4())
    if "email" in lowered:
        return "intruder@other-co.dev"
    if "url" in lowered:
        return "https://hooks.slack.com/services/T0/B0/intruder"
    if lowered in ("start", "start_date", "end", "end_date", "date"):
        return str(date.today() - timedelta(days=1))
    if "time" in lowered:
        return datetime.now(timezone.utc).isoformat()
    for option in schema.get("anyOf", [schema]):
        kind = option.get("type")
        if "enum" in option:
            return option["enum"][0]
        if kind in ("number", "integer"):
            return 1
        if kind == "boolean":
            return True
        if kind == "array":
            return []
        if kind == "object":
            return {}
        if kind == "string":
            return "intruder"
    return "intruder"


def _resolve(spec: dict, ref_or_schema: dict) -> dict:
    ref = ref_or_schema.get("$ref")
    return spec["components"]["schemas"][ref.rsplit("/", 1)[-1]] if ref else ref_or_schema


def _request_for(spec: dict, path: str, method: str, operation: dict, ids: dict):
    url = path
    for name in ids:
        url = url.replace("{" + name + "}", ids[name])
    if "{snapshot_id}" in url:
        url = url.replace("{snapshot_id}", ids["usage_snapshot_id" if "/usage/" in path else "cost_snapshot_id"])
    assert "{" not in url, f"no identifier for a path parameter in {path}"

    params = {}
    for parameter in operation.get("parameters", []):
        if parameter["in"] == "query" and (parameter.get("required") or parameter["name"] == "team_id"):
            params[parameter["name"]] = _value_for(parameter["name"], parameter.get("schema", {}), ids)

    body = None
    content = operation.get("requestBody", {}).get("content", {})
    if "application/json" in content:
        schema = _resolve(spec, content["application/json"]["schema"])
        properties = schema.get("properties", {})
        wanted = set(schema.get("required", [])) | ({"team_id"} & set(properties))
        body = {name: _value_for(name, _resolve(spec, properties[name]), ids) for name in wanted}
        if "config" in body:  # report config
            body["config"] = {"start_date": str(date.today()), "end_date": str(date.today())}
    return url, params, body


def test_no_operation_serves_or_changes_another_teams_data(pg_api, monkeypatch):
    # Stay offline: with CI's dummy Stripe key the billing routes would call Stripe for real.
    # Without a key they answer the deliberate 503 that the 5xx check below allows.
    from app.api.routes import billing

    monkeypatch.setattr(billing.settings, "STRIPE_SECRET_KEY", "")
    owner = pg_api.signed_in("tenant-a")
    ids = _own_everything(pg_api, owner)
    before = _state(pg_api, ids["team_id"])
    intruder = pg_api.signed_in("tenant-b")
    assert intruder.team_id != ids["team_id"]

    spec = app.openapi()
    swept, leaks = 0, []
    for path, operations in sorted(spec["paths"].items()):
        if not _is_tenant_scoped(path):
            continue
        for method, operation in operations.items():
            # Twice: once as plain team B, once also asking for team A by X-Team-Id.
            for headers in ({}, {"X-Team-Id": ids["team_id"]}):
                url, params, body = _request_for(spec, path, method, operation, ids)
                response = intruder.request(method.upper(), url, params=params, json=body, headers=headers)
                swept += 1
                text = response.text
                # experiment_id and event_id are random: they fill the path but belong to nobody
                a_values = [value for name, value in ids.items() if name not in ("experiment_id", "event_id")]
                names_a_resource = any(value in url for value in a_values) or params.get("team_id") == ids["team_id"]
                if response.status_code >= 500 and response.status_code != 503:
                    # 503 is the deliberate "billing is not configured" answer, not a crash
                    leaks.append((method.upper(), path, response.status_code, "server error", text[:150]))
                elif names_a_resource and response.status_code < 400:
                    leaks.append(
                        (method.upper(), path, response.status_code, "succeeded against team A's resource", text[:150])
                    )
                elif response.status_code < 400 and (MARKER in text or ids["team_id"] in text or A_COST in text):
                    # (error responses may echo the request, which itself names team A)
                    leaks.append(
                        (method.upper(), path, response.status_code, "response contains team A's data", text[:150])
                    )

    assert swept > 200, f"only {swept} operations were swept; the route table may have moved"
    assert leaks == [], "\n".join(map(str, leaks))
    assert _state(pg_api, ids["team_id"]) == before, "team A's data changed during the sweep"


def test_platform_admin_operations_reject_an_ordinary_user(pg_api):
    user = pg_api.signed_in("not-admin")
    spec = app.openapi()
    allowed = []
    for path, operations in sorted(spec["paths"].items()):
        if not path.startswith(("/api/v1/admin/", "/api/v1/alert-settings", "/api/v1/daily-digest")):
            continue
        for method in operations:
            url = path.replace("{team_id}", user.team_id).replace("{key_id}", str(uuid.uuid4()))
            response = user.request(method.upper(), url, json={})
            if response.status_code not in (401, 403):
                allowed.append((method.upper(), path, response.status_code))
    assert allowed == []


def test_a_duplicate_cost_snapshot_is_a_conflict_not_a_crash(pg_api):
    client = pg_api.signed_in("dup-cost")
    snapshot = {"date": "2026-12-01", "provider": "aws", "gpu_type": "a100", "cost_usd": 1.0}
    assert client.post("/api/v1/costs/", json=snapshot).status_code == 201
    again = client.post("/api/v1/costs/", json=snapshot)
    assert again.status_code == 409, again.text
