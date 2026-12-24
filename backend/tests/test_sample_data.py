"""HLX-076: a new team can load sample data, and it never mixes with real data.

Runs the real app on a scratch PostgreSQL database.
"""

import threading
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from test_onboarding_data_received import _send_cost, _status, _welcome
from test_rbac_viewer_matrix import _make_viewer_of

from app.models.cost import CostSnapshot, UsageSnapshot
from app.models.job import Job
from app.models.recommendation_action import RecommendationAction
from app.models.team import Team

URL = "/api/v1/sample-data"
YESTERDAY = date.today() - timedelta(days=1)


def _load(client):
    res = client.post(URL)
    assert res.status_code == 200, res.text
    assert res.json()["loaded"] is True


def _rows(pg_api, team_id):
    """(sample rows, real rows) over the three tables."""
    with pg_api.session() as db:
        flags = [
            flag
            for model in (CostSnapshot, UsageSnapshot, Job)
            for (flag,) in db.query(model.is_sample).filter(model.team_id == uuid.UUID(team_id))
        ]
    return flags.count(True), flags.count(False)


def test_an_admin_loads_and_removes_it(pg_api):
    client = pg_api.signed_in("sample")
    assert client.get(URL).json() == {"loaded": False, "loaded_at": None, "can_manage": True}

    _load(client)
    sample, real = _rows(pg_api, client.team_id)
    assert sample > 300 and real == 0
    _load(client)  # a second click changes nothing
    assert _rows(pg_api, client.team_id) == (sample, 0)

    assert client.delete(URL).status_code == 204
    assert _rows(pg_api, client.team_id) == (0, 0)
    assert client.get(URL).json()["loaded"] is False
    assert client.delete(URL).status_code == 204

    actions = [entry["action"] for entry in client.get(f"/api/v1/teams/{client.team_id}/audit-logs").json()]
    assert sorted(a for a in actions if a.startswith("sample_data")) == ["sample_data_loaded", "sample_data_removed"]


def test_every_feature_has_something_to_show(pg_api):
    client = pg_api.signed_in("showcase")
    _load(client)
    window = {"start_date": str(date.today() - timedelta(days=30)), "end_date": str(date.today())}

    advice = client.get("/api/v1/recommendations/", params=window)
    assert advice.status_code == 200, advice.text
    found = {r["type"]: r for r in advice.json()["recommendations"]}
    assert {"idle_gpu", "long_running_job", "off_hours_usage"} <= set(found)
    idle = [r for r in advice.json()["recommendations"] if r["type"] == "idle_gpu"]
    assert [(r["evidence"]["provider"], r["evidence"]["gpu_type"]) for r in idle] == [("gcp", "a100")]

    spikes = client.get("/api/v1/anomalies", params={"lookback_days": 30})
    assert spikes.status_code == 200, spikes.text
    spend = [a for a in spikes.json()["anomalies"] if a["type"] == "spend_spike"]
    assert [(a["provider"], a["gpu_type"]) for a in spend] == [("aws", "h100")]

    forecast = client.get("/api/v1/forecast/spend")
    assert forecast.status_code == 200, forecast.text
    assert len(forecast.json()["forecast"]) == 7


def test_it_is_refused_once_the_team_has_data(pg_api):
    client = pg_api.signed_in("has-data")
    _send_cost(pg_api, _welcome(client), days=2)
    res = client.post(URL)
    assert res.status_code == 409
    assert "already has its own data" in res.text
    assert _rows(pg_api, client.team_id) == (0, 2)
    assert client.delete(URL).status_code == 204
    assert _rows(pg_api, client.team_id) == (0, 2), "removing the sample took real rows"


def _ingest_cost(pg_api, client, key):
    _send_cost(pg_api, key, days=3)


def _ingest_usage(pg_api, client, key):
    metric = {"timestamp": f"{YESTERDAY}T12:00:00Z", "provider": "aws", "gpu_type": "h100", "gpu_hours": 4}
    body = {"metrics": [{**metric, "allocated_gpu_hours": 8}]}
    res = pg_api.anonymous().post("/api/v1/ingest/usage", headers={"X-API-Key": key}, json=body)
    assert res.status_code == 200, res.text


def _csv(pg_api, client, key):
    content = f"date,provider,gpu_type,cost_usd\n{YESTERDAY},aws,h100,10\n"
    res = client.post("/api/v1/costs/import-csv", files={"file": ("costs.csv", content, "text/csv")})
    assert res.status_code == 200, res.text


def _one_cost(pg_api, client, key):
    # The same day, provider and GPU type as a sample row
    body = {"date": str(YESTERDAY), "provider": "aws", "gpu_type": "h100", "cost_usd": 12.5}
    res = client.post("/api/v1/costs/", json=body)
    assert res.status_code == 201, res.text


def _one_job(pg_api, client, key):
    body = {"team_id": client.team_id, "model_name": "real", "provider": "aws", "gpu_type": "h100"}
    res = client.post("/api/v1/jobs/", json={**body, "start_time": f"{YESTERDAY}T01:00:00Z", "status": "running"})
    assert res.status_code == 201, res.text


def _cloud_sync(pg_api, client, key):
    from decimal import Decimal

    from app.integrations.daily_costs import SyncProgress, save_daily_costs

    with pg_api.session() as db:
        save_daily_costs(
            db,
            SyncProgress(),
            team_id=uuid.UUID(client.team_id),
            provider="aws",
            window=(YESTERDAY, date.today()),
            costs={(YESTERDAY, "h100"): Decimal("42")},
            metrics={},
        )
        saved = db.query(CostSnapshot).filter(CostSnapshot.team_id == uuid.UUID(client.team_id)).one()
        assert saved.cost_usd == Decimal("42"), "a real cost was added to a sample one"


@pytest.mark.parametrize("write", [_ingest_cost, _ingest_usage, _csv, _one_cost, _one_job, _cloud_sync])
def test_the_first_real_row_removes_the_sample(pg_api, write):
    client = pg_api.signed_in("first-real")
    key = _welcome(client)
    _load(client)
    write(pg_api, client, key)
    sample, real = _rows(pg_api, client.team_id)
    assert sample == 0, "sample rows are left next to real ones"
    assert real > 0
    assert client.get(URL).json()["loaded"] is False


def test_real_inference_spans_remove_the_sample(pg_api, monkeypatch):
    from app.tasks.inference_tasks import attribute_inference_costs

    monkeypatch.setattr(attribute_inference_costs, "delay", lambda *a: None)
    client = pg_api.signed_in("spans")
    _welcome(client)
    _load(client)
    from app.api.routes.inference import ingest_spans
    from app.models.team_api_key import TeamAPIKey

    now = datetime.now(timezone.utc)
    span = {"model_name": "m", "request_id": uuid.uuid4().hex, "started_at": now.isoformat(), "duration_ms": 5}
    with pg_api.session() as db:
        key = db.query(TeamAPIKey).filter(TeamAPIKey.team_id == uuid.UUID(client.team_id)).one()
        result = ingest_spans({"spans": [span]}, db, key)
    assert result["accepted"] == 1, result
    assert _rows(pg_api, client.team_id) == (0, 0)
    assert client.post(URL).status_code == 409


def test_a_refused_upload_keeps_the_sample(pg_api):
    client = pg_api.signed_in("bad-upload")
    _load(client)
    before = _rows(pg_api, client.team_id)
    bad = "date,provider,gpu_type,cost_usd\nnot-a-date,aws,h100,10\n"
    assert client.post("/api/v1/costs/import-csv", files={"file": ("c.csv", bad, "text/csv")}).status_code == 400
    assert _rows(pg_api, client.team_id) == before


def test_loading_waits_for_an_upload_in_progress(pg_api):
    """The upload has not committed when the click arrives: loading must see its rows, not miss them."""
    from app.services.sample_data import clear_sample_data

    client = pg_api.signed_in("race")
    team_id = uuid.UUID(client.team_id)
    answer = {}
    with pg_api.session() as db:
        clear_sample_data(db, team_id)
        db.add(CostSnapshot(team_id=team_id, date=YESTERDAY, provider="aws", gpu_type="h100", cost_usd=1))
        db.flush()
        click = threading.Thread(target=lambda: answer.update(status=client.post(URL).status_code))
        click.start()
        click.join(0.7)
        assert click.is_alive(), "loading did not wait for the upload"
        db.commit()
    click.join(10)
    assert answer == {"status": 409}
    assert _rows(pg_api, client.team_id) == (0, 1)


def test_a_viewer_sees_that_it_is_sample_data_but_cannot_change_it(pg_api):
    owner = pg_api.signed_in("owner")
    viewer = _make_viewer_of(pg_api, owner.team_id)
    assert viewer.post(URL).status_code == 403
    _load(owner)
    seen = viewer.get(URL).json()
    assert seen["loaded"] is True and seen["can_manage"] is False
    assert viewer.delete(URL).status_code == 403


def test_it_does_not_count_as_the_teams_first_data(pg_api):
    from app.models.team_activation import TeamActivation

    client = pg_api.signed_in("activation")
    _load(client)
    assert _status(client)["has_data"] is False
    assert _status(client)["cost_days"] == 0
    with pg_api.session() as db:
        row = db.query(TeamActivation).filter(TeamActivation.team_id == uuid.UUID(client.team_id)).first()
        assert row is None or row.first_data_at is None


def test_nobody_is_alerted_about_it(pg_api, monkeypatch):
    from app.models.alert_settings import AlertSettings
    from app.models.budget import BudgetEvent
    from app.tasks import budget_tasks, slack_tasks

    client = pg_api.signed_in("quiet")
    budget = {"environment": "prod", "monthly_budget_usd": 1, "alert_thresholds": [0.5], "is_enabled": True}
    assert client.post("/api/v1/budgets", json=budget).status_code == 201
    _load(client)
    monkeypatch.setattr(budget_tasks, "SessionLocal", pg_api.session)
    budget_tasks.budget_guardrails_tick.__wrapped__()
    with pg_api.session() as db:
        assert db.query(BudgetEvent).filter(BudgetEvent.team_id == uuid.UUID(client.team_id)).count() == 0

    team_id = uuid.UUID(client.team_id)
    with pg_api.session() as db:
        db.add(AlertSettings(team_id=team_id, enable_email=True, email_recipients="a@example.com"))
        db.commit()
        assert team_id not in slack_tasks._team_ids_with_alerts_enabled(db)
        assert team_id not in slack_tasks._teams_for_weekly_report(db, None)
    client.delete(URL)
    with pg_api.session() as db:
        assert team_id in slack_tasks._team_ids_with_alerts_enabled(db)


def test_it_does_not_leave_the_app_in_reports(pg_api):
    client = pg_api.signed_in("reports")
    config = {"start_date": str(YESTERDAY), "end_date": str(YESTERDAY)}
    report = client.post("/api/v1/reports", json={"name": "Monthly", "config": config}).json()
    link = client.post(f"/api/v1/reports/{report['id']}/share", json={}).json()["share_url"].rsplit("/", 1)[1]
    shared = f"/api/v1/share/{link}"
    assert pg_api.anonymous().get(shared).status_code == 200
    _load(client)
    assert client.post(f"/api/v1/reports/{report['id']}/run", json={"file_type": "csv"}).status_code == 409
    assert client.post(f"/api/v1/reports/{report['id']}/share", json={}).status_code == 409
    assert pg_api.anonymous().get(shared).status_code == 404
    client.delete(URL)
    assert pg_api.anonymous().get(shared).status_code == 200


def test_a_forecast_of_it_is_not_cached(pg_api):
    client = pg_api.signed_in("cache")
    _load(client)
    assert client.get("/api/v1/forecast/spend").status_code == 200
    client.delete(URL)
    assert client.get("/api/v1/forecast/spend").status_code == 400  # no history, not the old answer


def test_advice_marked_done_on_the_sample_is_removed_with_it(pg_api):
    client = pg_api.signed_in("savings")
    _load(client)
    with pg_api.session() as db:
        db.add(
            RecommendationAction(
                team_id=uuid.UUID(client.team_id),
                recommendation_fingerprint=uuid.uuid4().hex,
                status="applied",
                action_type="idle_gpu",
                estimated_savings_usd=500,
            )
        )
        db.commit()
    client.delete(URL)
    with pg_api.session() as db:
        team_id = uuid.UUID(client.team_id)
        assert db.query(RecommendationAction).filter(RecommendationAction.team_id == team_id).count() == 0
        assert db.get(Team, team_id).sample_data_loaded_at is None
