"""The command-line tool and the Python SDK against the real API, on PostgreSQL.

The CLI's own tests replace the API with canned answers, so they stay green when the API changes.
These run every command against the app itself.
"""

import csv
import io
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from typer.testing import CliRunner

from app.core.config import get_settings
from app.models.billing import BillingPlan, SubscriptionStatus, TeamSubscription
from app.models.cost import CostSnapshot, UsageSnapshot
from app.models.inference import ModelCostSummary
from app.models.job import Job

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "cli"), str(ROOT / "sdk")]

from heliox_cli import client as cli_client  # noqa: E402
from heliox_cli import config as cli_config  # noqa: E402
from heliox_cli.main import app as heliox  # noqa: E402


@pytest.fixture
def cli(pg_api, monkeypatch, tmp_path):
    """Runs `heliox …` with the app behind it and a key store of its own. Returns the command's result."""
    store = {}
    monkeypatch.setattr(cli_config, "_CONFIG_DIR", tmp_path)
    monkeypatch.setattr(cli_config, "_CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setattr("keyring.get_password", lambda *_: store.get("key"))
    monkeypatch.setattr("keyring.set_password", lambda *args: store.update(key=args[-1]))
    monkeypatch.setattr("keyring.delete_password", lambda *_: store.clear())
    monkeypatch.delenv("HELIOX_API_KEY", raising=False)

    def http_client(headers, timeout, **_):
        http = pg_api.anonymous()
        http.headers.update(headers)
        return http

    monkeypatch.setattr(cli_client.httpx, "Client", http_client)
    monkeypatch.setenv("HELIOX_API_URL", "http://testserver")

    def run(*args, ok=True, **kwargs):
        result = CliRunner().invoke(heliox, list(args), env={"COLUMNS": "250"}, **kwargs)
        assert result.exception is None or isinstance(result.exception, SystemExit), result.exception
        assert (result.exit_code == 0) is ok, result.output
        return result

    run.store = store
    return run


@pytest.fixture
def owner(pg_api):
    """The owner of a Growth team: full-access API keys need that plan."""
    user = pg_api.signed_in("cli")
    with pg_api.session() as db:
        db.add(
            TeamSubscription(
                team_id=UUID(user.team_id),
                stripe_customer_id=f"cus_{uuid4().hex}",
                plan=BillingPlan.GROWTH,
                status=SubscriptionStatus.ACTIVE,
            )
        )
        db.commit()
    return user


@pytest.fixture
def signed_in(cli, owner, pg_api):
    cli("auth", "login", "--email", owner.email, input=f"{pg_api.password}\n")
    cli.team_id = UUID(owner.team_id)
    return cli


def _json(result):
    return json.loads(result.stdout)


def test_login_stores_a_working_key_and_replaces_this_computers_earlier_one(cli, owner, pg_api, monkeypatch):
    monkeypatch.setattr(get_settings(), "CSRF_PROTECTION_ENABLED", True)
    cli("auth", "login", "--email", owner.email, input=f"{pg_api.password}\n")
    first = cli.store["key"]
    assert owner.team_id in cli("auth", "whoami").output

    cli("auth", "login", "--email", owner.email, input=f"{pg_api.password}\n")
    assert cli.store["key"] != first
    keys = f"/api/v1/teams/{owner.team_id}/api-keys"
    assert len([k for k in owner.get(keys).json() if k["is_active"]]) == 1

    # A colleague on the same computer has the same key name, and keeps their key
    mine = cli.store["key"]
    cli_config._CONFIG_FILE.unlink()
    cli("auth", "login", "--email", owner.email, input=f"{pg_api.password}\n")
    assert len([k for k in owner.get(keys).json() if k["is_active"]]) == 2
    assert pg_api.anonymous().get("/api/v1/jobs/", headers={"X-API-Key": mine}).status_code == 200

    cli("auth", "logout")
    assert "Not logged in" in cli("costs", "summary", ok=False).output


def test_login_says_why_it_failed(cli, pg_api):
    free = pg_api.signed_in("free")
    wrong = cli("auth", "login", "--email", free.email, input="nope\n", ok=False)
    assert "password" in wrong.output.lower()
    refused = cli("auth", "login", "--email", free.email, input=f"{pg_api.password}\n", ok=False)
    assert "Growth plan" in refused.output
    assert not cli.store


def test_login_works_without_a_keyring(cli, owner, pg_api, monkeypatch):
    def none(*_):
        raise RuntimeError("no keyring")

    for name in ("get_password", "set_password", "delete_password"):
        monkeypatch.setattr(f"keyring.{name}", none)
    cli("auth", "login", "--email", owner.email, input=f"{pg_api.password}\n")
    stored = cli_config._CONFIG_DIR / ".credentials"
    assert stored.stat().st_mode & 0o777 == 0o600
    cli("costs", "summary")
    cli("auth", "logout")
    assert not stored.exists()


def test_costs(signed_in, pg_api):
    today = datetime.now(timezone.utc).date()
    with pg_api.session() as db:
        for days_ago, gpu, cost in [(0, "h100", 700), (1, "a100", 300), (5, "h100", 50), (40, "h100", 9000)]:
            db.add(
                CostSnapshot(
                    team_id=signed_in.team_id,
                    date=today - timedelta(days=days_ago),
                    provider="aws",
                    gpu_type=gpu,
                    cost_usd=cost,
                )
            )
        db.commit()

    assert _json(signed_in("costs", "summary", "-o", "json"))["total_cost_usd"] == 1050
    shown = signed_in("costs", "summary").output
    assert "$1,050.00" in shown and "aws h100 ($750.00)" in shown
    assert _json(signed_in("costs", "summary", "--days", "2", "-o", "json"))["total_cost_usd"] == 1000

    rows = list(csv.DictReader(io.StringIO(signed_in("costs", "by-gpu", "-o", "csv").stdout)))
    assert [(r["gpu_type"], float(r["cost_usd"])) for r in rows] == [("h100", 750), ("a100", 300)]
    assert "$750.00" in signed_in("costs", "by-gpu").output

    assert [d["cost_usd"] for d in _json(signed_in("costs", "history", "-d", "30", "-o", "json"))] == [50, 300, 700]
    assert "$700.00" in signed_in("costs", "history").output


def test_jobs_show_only_the_keys_own_team(signed_in, pg_api):
    other = pg_api.signed_in("other")
    ids = {}
    with pg_api.session() as db:
        for team, model in [(signed_in.team_id, "llama-70b[/red]"), (UUID(other.team_id), "secret-model")]:
            job = Job(team_id=team, job_id=f"run-{uuid4().hex[:8]}", model_name=model, gpu_type="h100", provider="aws")
            job.status = "completed"
            db.add(job)
            db.flush()
            ids[model] = str(job.id)
        db.commit()

    assert [j["model_name"] for j in _json(signed_in("jobs", "list", "-o", "json"))] == ["llama-70b[/red]"]
    assert "llama-70b[/red]" in signed_in("jobs", "list", "--status", "completed").output
    assert "No jobs" in signed_in("jobs", "list", "--status", "failed").output
    assert "llama-70b" in signed_in("jobs", "show", ids["llama-70b[/red]"]).output
    assert "Job not found" in signed_in("jobs", "show", ids["secret-model"], ok=False).output

    # The key reads jobs, for its own team only, and changes nothing
    http = pg_api.anonymous()
    http.headers["X-API-Key"] = signed_in.store["key"]
    assert http.get("/api/v1/jobs/", params={"team_id": other.team_id}).status_code == 403
    assert http.delete(f"/api/v1/jobs/{ids['llama-70b[/red]']}").status_code == 401
    http.headers["X-API-Key"] = "hx_wrong"
    assert http.get("/api/v1/jobs/").status_code == 401


def test_which_keys_read_jobs(signed_in, owner, pg_api):
    jobs = "/api/v1/jobs/"
    ingest = owner.post(
        f"/api/v1/teams/{owner.team_id}/api-keys",
        json={"key_name": "agent", "team_id": owner.team_id, "scope": "ingest"},
    ).json()["api_key"]
    assert pg_api.anonymous().get(jobs, headers={"X-API-Key": ingest}).status_code == 403

    # A key that isn't valid gives way to the session; a valid one counts before it
    other = pg_api.signed_in("other")
    assert other.get(jobs, headers={"X-API-Key": "hx_wrong"}).status_code == 200
    key = {"X-API-Key": signed_in.store["key"]}
    assert other.get(jobs, params={"team_id": other.team_id}, headers=key).status_code == 403
    assert other.get(jobs, params={"team_id": owner.team_id}, headers=key).status_code == 200

    for row in owner.get(f"/api/v1/teams/{owner.team_id}/api-keys").json():
        owner.delete(f"/api/v1/teams/{owner.team_id}/api-keys/{row['id']}")
    assert pg_api.anonymous().get(jobs, headers=key).status_code == 401


def test_budgets_are_created_then_changed(signed_in, pg_api):
    with pg_api.session() as db:
        today = datetime.now(timezone.utc).date()
        db.add(CostSnapshot(team_id=signed_in.team_id, date=today, provider="aws", gpu_type="h100", cost_usd=10))
        db.commit()
    assert "No budget" in signed_in("budgets", "list").output
    signed_in("budgets", "set", "Training", "1000")
    signed_in("budgets", "set", "Training", "2500", "--threshold", "90")
    (budget,) = _json(signed_in("budgets", "list", "-o", "json"))
    assert (budget["project"], float(budget["monthly_budget_usd"])) == ("training", 2500)
    assert budget["alert_thresholds"] == [0.9, 1.0]
    assert "90%, 100%" in signed_in("budgets", "list").output
    assert "$2,500.00" in signed_in("budgets", "status").output
    assert "training" in signed_in("costs", "summary").output


def test_anomalies(signed_in, pg_api):
    today = datetime.now(timezone.utc).date()
    with pg_api.session() as db:
        for days_ago in range(0, 16):
            db.add(
                CostSnapshot(
                    team_id=signed_in.team_id,
                    date=today - timedelta(days=days_ago),
                    provider="aws",
                    gpu_type="h100",
                    cost_usd=5000 if days_ago == 1 else 100,
                )
            )
        db.commit()
    found = _json(signed_in("anomalies", "list", "-o", "json"))["anomalies"]
    spike = next(a for a in found if a["type"] == "spend_spike")
    assert spike["date"] == str(today - timedelta(days=1))
    assert spike["date"] in signed_in("anomalies", "list").output
    assert spike["date"] in signed_in("anomalies", "list", "-o", "csv").stdout


def test_inference(signed_in, pg_api):
    with pg_api.session() as db:
        db.add(
            ModelCostSummary(
                team_id=signed_in.team_id,
                model_name="llama-70b",
                date=date.today(),
                request_count=4,
                total_cost_usd=2.0,
                avg_cost_per_request=0.5,
                avg_duration_ms=120.0,
            )
        )
        db.commit()
    signed_in("inference", "models")
    assert "$2.0000" in signed_in("inference", "summary").output
    assert "llama-70b" in signed_in("inference", "top").output
    assert _json(signed_in("inference", "top", "-o", "json"))["models"][0]["total_requests"] == 4


def test_the_sdk_example_sends_usage(signed_in, pg_api, monkeypatch):
    import heliox_sdk

    def post(url, json, headers, timeout):
        reply = pg_api.anonymous().post(url, json=json, headers=headers)
        reply.raise_for_status()
        return reply

    monkeypatch.setattr(heliox_sdk.requests, "post", post)
    metric = heliox_sdk.build_metric(
        provider="aws", gpu_type="a100", gpu_hours=1.5, allocated_gpu_hours=2, tags={"env": "prod"}
    )
    heliox_sdk.send_usage(endpoint="http://testserver", api_key=signed_in.store["key"], metrics=[metric])
    with pg_api.session() as db:
        usage = db.query(UsageSnapshot).filter(UsageSnapshot.team_id == signed_in.team_id).one()
    assert (float(usage.gpu_hours), float(usage.allocated_gpu_hours)) == (1.5, 2)
