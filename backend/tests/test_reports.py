"""Tests for saved reports and exports."""

from datetime import date, datetime, timedelta
import hashlib
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api.routes import reports as reports_routes
from app.api.routes.reports import create_report, create_share_link, get_report, list_reports
from app.api.routes.share import get_shared_report
from app.core.db import get_db
from app.main import app
from app.models.cost import CostSnapshot, UsageSnapshot
from app.models.job import Job
from app.models.reporting import ReportShareLink, SavedReport
from app.models.team import Team
from app.models.team_api_key import TeamAPIKey
from app.schemas.reporting import (
    ReportConfig,
    ReportSection,
    ReportShareCreate,
    SavedReportCreate,
)
from app.services import reports as reports_service
from app.services.reports import ReportService


def _api_key(team_id):
    return type("obj", (), {"team_id": team_id})()


def _seed_report(db_session, team_id):
    config = ReportConfig(
        start_date=date(2026, 1, 1),
        end_date=date(2026, 1, 3),
        sections=[
            ReportSection.overview_kpis,
            ReportSection.daily_spend,
            ReportSection.idle_waste,
            ReportSection.top_models,
            ReportSection.top_recommendations,
        ],
    )
    payload = SavedReportCreate(name="Board Report", description="Q1 summary", config=config)
    report = create_report(payload=payload, db=db_session, auth_ctx=_api_key(team_id))
    return report


def _seed_metrics(db_session, team_id):
    for offset, amount in enumerate([100, 120, 80]):
        snapshot_date = date(2026, 1, 1) + timedelta(days=offset)
        db_session.add(
            CostSnapshot(
                team_id=team_id,
                date=snapshot_date,
                provider="aws",
                gpu_type="a100",
                cost_usd=amount,
            )
        )
        db_session.add(
            UsageSnapshot(
                team_id=team_id,
                date=snapshot_date,
                provider="aws",
                gpu_type="a100",
                environment="prod",
                project="ml",
                gpu_hours=8,
            )
        )
    db_session.add(
        Job(
            job_id="job-123",
            team_id=team_id,
            model_name="bert",
            provider="aws",
            gpu_type="a100",
            environment="prod",
            start_time=datetime(2026, 1, 2, 9, 0, 0),
            end_time=datetime(2026, 1, 2, 11, 0, 0),
            status="completed",
        )
    )
    db_session.commit()


def test_report_tenant_isolation(db_session):
    team_a = Team(name="Team A")
    team_b = Team(name="Team B")
    db_session.add_all([team_a, team_b])
    db_session.commit()

    report_a = _seed_report(db_session, team_a.id)
    _seed_report(db_session, team_b.id)

    results = list_reports(db=db_session, team_api_key=_api_key(team_a.id))
    assert len(results) == 1
    assert results[0].team_id == team_a.id

    with pytest.raises(HTTPException) as exc:
        get_report(report_id=report_a.id, db=db_session, team_api_key=_api_key(team_b.id))
    assert exc.value.status_code == 404


def test_share_token_access_and_expiry(db_session):
    team = Team(name="Team Share")
    db_session.add(team)
    db_session.commit()

    report = _seed_report(db_session, team.id)
    _seed_metrics(db_session, team.id)

    token = "token-value"
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    link = ReportShareLink(
        team_id=team.id,
        report_id=report.id,
        token_hash=token_hash,
        expires_at=datetime.utcnow() + timedelta(days=1),
    )
    db_session.add(link)
    db_session.commit()

    response = get_shared_report(token=token, db=db_session)
    assert response.id == report.id

    link.expires_at = datetime.utcnow() - timedelta(days=1)
    db_session.add(link)
    db_session.commit()
    with pytest.raises(HTTPException) as exc:
        get_shared_report(token=token, db=db_session)
    assert exc.value.status_code == 404


@pytest.mark.parametrize(
    "share_base, expected",
    [("", "https://app.example.com"), ("https://reports.example.com/", "https://reports.example.com")],
)
def test_new_share_link_opens_on_the_web_app(db_session, monkeypatch, share_base, expected):
    monkeypatch.setattr(reports_routes.settings, "FRONTEND_URL", "https://app.example.com/")
    monkeypatch.setattr(reports_routes.settings, "REPORT_SHARE_BASE_URL", share_base)
    team = Team(name="Share Link Team")
    db_session.add(team)
    db_session.commit()
    report = _seed_report(db_session, team.id)
    _seed_metrics(db_session, team.id)

    shared = create_share_link(
        report_id=report.id,
        payload=ReportShareCreate(),
        request=None,  # the address the API was called on must not matter
        db=db_session,
        auth_ctx=_api_key(team.id),
    )
    base, _, token = shared.share_url.rpartition("/share/")
    assert base == expected

    # The page reads the report through the /api proxy, signed out
    app.dependency_overrides[get_db] = lambda: db_session
    try:
        client = TestClient(app)
        response = client.get(f"/api/v1/share/{token}")
        wrong = client.get(f"/api/v1/share/{token}x")
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert response.status_code == 200
    assert response.json()["id"] == str(report.id)
    assert wrong.status_code == 404


def test_report_csv_schema(db_session, tmp_path, monkeypatch):
    team = Team(name="CSV Team")
    db_session.add(team)
    db_session.commit()

    report = _seed_report(db_session, team.id)
    _seed_metrics(db_session, team.id)

    monkeypatch.setattr(reports_service.settings, "REPORT_STORAGE_PATH", str(tmp_path))
    service = ReportService(db_session)
    run = service.generate_report(team_id=team.id, report=report, file_type="csv")
    assert run.storage_path
    contents = Path(run.storage_path).read_text(encoding="utf-8")
    assert "# Overview KPIs" in contents
    assert "metric,value" in contents
    assert "# Daily Spend" in contents
    assert "date,spend_usd" in contents
    assert "# Top Models" in contents


def test_report_pdf_generation(db_session, tmp_path, monkeypatch):
    team = Team(name="PDF Team")
    db_session.add(team)
    db_session.commit()

    report = _seed_report(db_session, team.id)
    _seed_metrics(db_session, team.id)

    monkeypatch.setattr(reports_service.settings, "REPORT_STORAGE_PATH", str(tmp_path))
    service = ReportService(db_session)
    run = service.generate_report(team_id=team.id, report=report, file_type="pdf")
    assert run.storage_path
    assert Path(run.storage_path).exists()
    assert Path(run.storage_path).stat().st_size > 0


@pytest.fixture
def report_api(db_session):
    """(client for a new team, client for another team), each with its own API key."""
    clients = []
    for number in (1, 2):
        team = Team(name=f"Report API {number}")
        db_session.add(team)
        db_session.flush()
        key = f"sk_test_reports_{number}"
        db_session.add(TeamAPIKey(team_id=team.id, key_name="k", key_hash=TeamAPIKey.hash_key(key), is_active=True))
        clients.append(TestClient(app, headers={"X-API-Key": key}))
    db_session.commit()
    app.dependency_overrides[get_db] = lambda: db_session
    try:
        yield clients
    finally:
        app.dependency_overrides.pop(get_db, None)


def _report_body(**filters):
    config = {"start_date": "2026-01-01", "end_date": "2026-01-03", "sections": ["daily_spend"], "filters": filters}
    return {"name": "Monthly", "config": config}


def test_a_revoked_share_link_stops_working(report_api):
    ours, theirs = report_api
    report_id = ours.post("/api/v1/reports", json=_report_body()).json()["id"]
    links = f"/api/v1/reports/{report_id}/share"
    kept, revoked = ours.post(links, json={}).json(), ours.post(links, json={}).json()
    public = {link["id"]: f"/api/v1/share/{link['share_url'].rpartition('/')[2]}" for link in (kept, revoked)}
    assert {link["id"] for link in ours.get(links).json()} == {kept["id"], revoked["id"]}
    assert "share_url" not in ours.get(links).json()[0]

    # Another team can neither see nor revoke it
    assert theirs.get(links).status_code == 404
    assert theirs.delete(f"{links}/{revoked['id']}").status_code == 404
    assert ours.get(public[revoked["id"]]).status_code == 200

    assert ours.delete(f"{links}/{revoked['id']}").status_code == 204
    assert ours.get(public[revoked["id"]]).status_code == 404
    assert ours.get(public[kept["id"]]).status_code == 200
    assert [link["id"] for link in ours.get(links).json()] == [kept["id"]]
    assert ours.delete(f"{links}/{revoked['id']}").status_code == 404


def test_expired_links_are_not_listed(report_api, db_session):
    ours, _ = report_api
    report_id = ours.post("/api/v1/reports", json=_report_body()).json()["id"]
    ours.post(f"/api/v1/reports/{report_id}/share", json={})
    db_session.query(ReportShareLink).update({"expires_at": datetime(2026, 1, 1)})
    db_session.commit()
    assert ours.get(f"/api/v1/reports/{report_id}/share").json() == []


@pytest.mark.parametrize("name", ["environment", "model", "team"])
def test_a_report_cannot_be_saved_with_a_filter_that_would_not_apply(report_api, name):
    """Spend is stored per day, provider and GPU type, so these can't narrow it."""
    ours, _ = report_api
    assert ours.post("/api/v1/reports", json=_report_body(**{name: "prod"})).status_code == 422

    report_id = ours.post("/api/v1/reports", json=_report_body(**{name: None})).json()["id"]
    change = {"config": _report_body(**{name: "prod"})["config"]}
    assert ours.put(f"/api/v1/reports/{report_id}", json=change).status_code == 422


def test_reports_saved_with_filters_still_open(report_api, db_session):
    ours, _ = report_api
    report_id = ours.post("/api/v1/reports", json=_report_body()).json()["id"]
    saved = db_session.query(SavedReport).one()
    saved.config_json = _report_body(environment="prod")["config"]
    db_session.commit()
    assert ours.get(f"/api/v1/reports/{report_id}").json()["config"]["filters"]["environment"] == "prod"
