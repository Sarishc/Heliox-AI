"""
Every mutating team operation, called by a VIEWER of that team.

Generated from the OpenAPI route table, like the wrong-tenant sweep: team A owns one of everything,
and a user whose only membership is VIEWER of team A calls each POST, PUT, PATCH and DELETE with
team A's identifiers. None may succeed (except the read-only and self-service operations listed
below), and team A's data must be unchanged afterwards.

Needs PostgreSQL (HELIOX_MIGRATION_TEST_SERVER_URL) and Redis; see conftest.pg_api.
"""

from test_wrong_tenant_sweep import _is_tenant_scoped, _own_everything, _request_for, _state

from app.main import app

MUTATING = ("post", "put", "patch", "delete")

# POST operations that only read or compute, or act on the caller alone. A viewer may use them.
VIEWER_MAY_CALL: dict[tuple[str, str], str] = {
    ("POST", "/api/v1/reports/{report_id}/run"): "runs a saved report: an export of data the viewer can already read",
    ("POST", "/api/v1/assistant/query"): "answers a question from data the viewer can already read",
    ("POST", "/api/v1/events/{event_id}/read"): "acknowledges a notification",
    ("POST", "/api/v1/problems"): "emails support about a problem; changes nothing in the team",
    ("POST", "/api/v1/teams/"): "creates a new team owned by the caller; team A is untouched",
}


# Bodies the generated one does not satisfy: the handler checks the role inline, after body validation.
VALID_BODIES = {
    ("POST", "/api/v1/alerts/email"): lambda ids: {
        "team_id": ids["team_id"],
        "enable_email": True,
        "email_recipients": "viewer-matrix@example.com",
    },
}


def _fingerprint(pg_api, team_id):
    """Team A's data, minus the report runs a viewer may add by running a report."""
    state = _state(pg_api, team_id)
    state["counts"].pop("report_runs")
    return state


def _make_viewer_of(pg_api, team_id):
    """A new user whose only membership is VIEWER of team_id."""
    from app.models.team_member import TeamMember, TeamRole

    viewer = pg_api.signed_in("viewer")
    with pg_api.session() as db:
        rows = db.query(TeamMember).join(TeamMember.user).filter_by(email=viewer.email).all()
        assert len(rows) == 1, "a new user belongs to exactly one team (their own)"
        rows[0].team_id = team_id
        rows[0].role = TeamRole.VIEWER
        db.commit()
    assert viewer.get("/api/v1/me").json()["team_id"] == team_id
    return viewer


def test_a_viewer_cannot_change_anything_in_the_team(pg_api, monkeypatch):
    # Stay offline: with CI's dummy Stripe key the billing routes would call Stripe for real.
    from app.api.routes import billing

    monkeypatch.setattr(billing.settings, "STRIPE_SECRET_KEY", "")
    owner = pg_api.signed_in("owner")
    ids = _own_everything(pg_api, owner)
    viewer = _make_viewer_of(pg_api, ids["team_id"])
    before = _fingerprint(pg_api, ids["team_id"])

    spec = app.openapi()
    checked, allowed = 0, []
    for path, operations in sorted(spec["paths"].items()):
        if not _is_tenant_scoped(path):
            continue
        for method, operation in operations.items():
            if method not in MUTATING:
                continue
            url, params, body = _request_for(spec, path, method, operation, ids)
            if (method.upper(), path) in VALID_BODIES:
                body = VALID_BODIES[(method.upper(), path)](ids)
            response = viewer.request(method.upper(), url, params=params, json=body)
            checked += 1
            if (method.upper(), path) in VIEWER_MAY_CALL:
                pass
            elif response.status_code not in (401, 403, 404):
                # A 422 would mean the body was refused before any role check ran: that proves nothing.
                allowed.append((method.upper(), path, response.status_code, response.text[:120]))
            elif response.status_code >= 500 and response.status_code != 503:
                allowed.append((method.upper(), path, response.status_code, "server error"))

    assert checked > 50, f"only {checked} mutating operations were checked; the route table may have moved"
    assert allowed == [], "a viewer could call:\n" + "\n".join(map(str, allowed))
    assert _fingerprint(pg_api, ids["team_id"]) == before, "team A's data changed while a viewer called every write"


def test_the_owner_and_an_api_key_keep_the_writes_a_viewer_lost(pg_api):
    from datetime import date

    owner = pg_api.signed_in("owner")
    ids = _own_everything(pg_api, owner)
    day = str(date.today())
    snapshot = {"date": day, "provider": "aws", "gpu_type": "a100", "cost_usd": 12.5}

    created = owner.post("/api/v1/costs/", json=snapshot)
    assert created.status_code == 201, created.text
    assert owner.delete(f"/api/v1/costs/{created.json()['id']}").status_code == 204
    share = owner.post(f"/api/v1/reports/{ids['report_id']}/share", json={"expires_in_days": 1})
    assert share.status_code == 201, share.text
    # An empty batch: inserting a row fails on PostgreSQL until HLX-017 adds created_at defaults.
    metrics = owner.post("/api/v1/analytics/business-metrics", json={"metrics": []})
    assert metrics.status_code == 200, metrics.text

    # Minted directly: a free team's second key needs the Growth plan, and the plan is not under test.
    from app.models.team_api_key import TeamAPIKey

    raw_key = TeamAPIKey.generate_key()
    with pg_api.session() as db:
        db.add(
            TeamAPIKey(team_id=ids["team_id"], key_name="writer", key_hash=TeamAPIKey.hash_key(raw_key), is_active=True)
        )
        db.commit()
    by_key = pg_api.anonymous()
    by_key.headers["X-API-Key"] = raw_key
    by_key_created = by_key.post("/api/v1/costs/", json={**snapshot, "gpu_type": "h100"})
    assert by_key_created.status_code == 201, by_key_created.text
    assert by_key.delete(f"/api/v1/costs/{by_key_created.json()['id']}").status_code == 204
    by_key_share = by_key.post(f"/api/v1/reports/{ids['report_id']}/share", json={"expires_in_days": 1})
    assert by_key_share.status_code == 201, by_key_share.text
    assert by_key.post("/api/v1/analytics/business-metrics", json={"metrics": []}).status_code == 200
