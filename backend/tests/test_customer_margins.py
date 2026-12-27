"""Profit per customer: every day's bill is shared out once, and a missing figure never looks like a loss."""

import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from test_onboarding_data_received import _welcome
from test_rbac_viewer_matrix import _make_viewer_of

from app.models.cost import CostSnapshot
from app.models.inference import InferenceSpan
from app.models.job import Job
from app.services.inference_cost_attribution import attribute_costs_for_window, rollup_daily_summaries
from app.models.inference import ModelCostSummary

URL = "/api/v1/margins"
TODAY = datetime.now(timezone.utc).date()
DAY = TODAY - timedelta(days=3)
ONE_DAY = {"start_date": str(DAY), "end_date": str(DAY)}


def _bill(pg_api, team_id, cost, provider="aws", gpu="a100", day=DAY):
    with pg_api.session() as db:
        db.add(CostSnapshot(team_id=uuid.UUID(team_id), date=day, provider=provider, gpu_type=gpu, cost_usd=cost))
        db.commit()


def _span(customer=None, ms=1000.0, day=DAY, **extra):
    return {
        "model_name": "ranker",
        "request_id": uuid.uuid4().hex,
        "cluster_name": "aws",
        "gpu_type": "A100",
        "duration_ms": ms,
        "started_at": f"{day}T12:00:00Z",
        "customer_id": customer,
        **extra,
    }


def _send(pg_api, key, *spans):
    res = pg_api.anonymous().post("/api/v1/inference/spans", json={"spans": list(spans)}, headers={"X-API-Key": key})
    assert res.status_code == 202, res.text
    assert res.json()["rejected"] == 0, res.text


def _pay(client, customer, usd, month=None, name=None):
    row = {"customer_id": customer, "month": month or f"{DAY:%Y-%m}", "revenue_usd": str(usd), "customer_name": name}
    res = client.put(f"{URL}/revenue", json={"rows": [row]})
    assert res.status_code == 200, res.text


def _report(client, **params):
    res = client.get(URL, params=params or ONE_DAY)
    assert res.status_code == 200, res.text
    body = res.json()
    return body, {c["customer_id"]: c for c in body["customers"]}


@pytest.fixture
def team(pg_api):
    client = pg_api.signed_in("margins")
    return client, _welcome(client)


def _days_in_month(day: date) -> int:
    return ((day.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)).day


def test_the_days_bill_is_shared_out_once_whatever_the_batches(pg_api, team):
    client, key = team
    _bill(pg_api, client.team_id, 100)
    _send(pg_api, key, _span("acme", 3000))
    _send(pg_api, key, _span("globex", 1000))
    body, customers = _report(client)
    assert customers["acme"]["cost_usd"] == 75
    assert customers["globex"]["cost_usd"] == 25
    assert body["cost_usd"] == body["gpu_spend_usd"] == 100
    assert body["other_gpu_spend_usd"] == 0


def test_stored_request_costs_add_up_to_the_bill_too(pg_api, team):
    """Each batch used to be charged the whole day's bill."""
    client, key = team
    team_id = uuid.UUID(client.team_id)
    _bill(pg_api, client.team_id, 100)
    window = (datetime.combine(DAY, datetime.min.time(), timezone.utc),)
    window += (window[0] + timedelta(days=1),)
    for customer in ("acme", "globex", "initech"):
        _send(pg_api, key, _span(customer, input_tokens=600, output_tokens=400))
        with pg_api.session() as db:
            attribute_costs_for_window(db, team_id, *window)
            db.commit()
    with pg_api.session() as db:
        costs = [s.cost_usd for s in db.query(InferenceSpan).filter(InferenceSpan.team_id == team_id)]
        assert sum(costs) == pytest.approx(100)
        # Rolling the day up twice doesn't add rows
        rollup_daily_summaries(db, team_id, DAY)
        rollup_daily_summaries(db, team_id, DAY)
        summaries = db.query(ModelCostSummary).filter(ModelCostSummary.team_id == team_id).all()
        assert [(s.request_count, s.total_cost_usd) for s in summaries] == [(3, pytest.approx(100))]


def test_profit_loss_and_missing_revenue(pg_api, team):
    client, key = team
    _bill(pg_api, client.team_id, 90)
    _send(pg_api, key, _span("good"), _span("bad"), _span("new"))
    month = _days_in_month(DAY)
    _pay(client, "good", 100 * month, name="Good Co")
    _pay(client, "bad", 10 * month)
    body, customers = _report(client)
    assert [c["customer_id"] for c in body["customers"]] == ["bad", "good", "new"]
    assert (customers["good"]["margin_usd"], customers["good"]["margin_pct"]) == (70, 70)
    assert customers["good"]["name"] == "Good Co"
    assert (customers["bad"]["margin_usd"], customers["bad"]["status"]) == (-20, "loss")
    assert (customers["new"]["margin_usd"], customers["new"]["status"]) == (None, "no_revenue")
    assert (body["revenue_usd"], body["cost_usd"], body["margin_usd"]) == (110, 90, 20)


def test_revenue_holds_until_a_newer_month(pg_api, team):
    client, _ = team
    old = (TODAY.replace(day=1) - timedelta(days=62)).replace(day=1)
    _pay(client, "acme", 310, month=f"{old:%Y-%m}")
    _, customers = _report(client)
    assert customers["acme"]["revenue_usd"] == pytest.approx(310 / _days_in_month(DAY), abs=0.01)
    _pay(client, "acme", 0, month=f"{DAY:%Y-%m}")  # left
    assert _report(client)[1] == {}


def test_revenue_that_starts_after_the_first_request_gives_no_margin(pg_api, team):
    client, key = team
    _bill(pg_api, client.team_id, 50)
    _send(pg_api, key, _span("acme"))
    following = (DAY.replace(day=28) + timedelta(days=4)).replace(day=1)
    _pay(client, "acme", 1000, month=f"{following:%Y-%m}")
    _, customers = _report(client)
    assert customers["acme"]["status"] == "no_revenue"


def test_api_models_cost_their_tokens_or_what_was_charged(pg_api, team):
    client, key = team
    _bill(pg_api, client.team_id, 40)
    res = client.put(
        f"{URL}/prices",
        json={"model_name": "chat", "input_usd_per_million": "2", "output_usd_per_million": "10"},
    )
    assert res.status_code == 200, res.text
    chat = {"model_name": "chat", "cluster_name": None, "gpu_type": None}
    _send(
        pg_api,
        key,
        _span("acme", **chat, input_tokens=1_000_000, output_tokens=500_000, request_count=200),
        _span("globex", **{**chat, "model_name": "other"}, api_cost_usd=1.25),
        _span("acme"),
    )
    body, customers = _report(client)
    # The GPU bill goes only to the request that ran on GPUs
    assert (customers["acme"]["api_cost_usd"], customers["acme"]["gpu_cost_usd"]) == (7, 40)
    assert customers["acme"]["requests"] == 201
    assert (customers["globex"]["api_cost_usd"], customers["globex"]["gpu_cost_usd"]) == (1.25, 0)
    assert body["cost_usd"] == 48.25


def test_untagged_requests_and_training_are_shown_apart(pg_api, team):
    client, key = team
    _bill(pg_api, client.team_id, 100)
    _bill(pg_api, client.team_id, 500, gpu="h100")
    noon = datetime.combine(DAY, datetime.min.time(), timezone.utc)
    with pg_api.session() as db:
        for kind, hours in (("inference", 6), ("training", 18)):
            db.add(
                Job(
                    team_id=uuid.UUID(client.team_id),
                    job_id=kind,
                    model_name=kind,
                    provider="aws",
                    gpu_type="a100",
                    job_type=kind,
                    start_time=noon,
                    end_time=noon + timedelta(hours=hours),
                    status="completed",
                )
            )
        db.commit()
    _send(pg_api, key, _span("acme"), _span(None))
    body, customers = _report(client)
    assert customers["acme"]["cost_usd"] == 12.5  # a quarter of the A100s' time was serving
    assert body["untagged"]["cost_usd"] == 12.5
    assert body["other_gpu_spend_usd"] == 575


def test_requests_that_name_no_gpu_never_exceed_the_bills(pg_api, team):
    client, key = team
    _bill(pg_api, client.team_id, 100)
    _bill(pg_api, client.team_id, 300, gpu="h100")
    _bill(pg_api, client.team_id, 50, provider="gcp", gpu="l4")
    _send(
        pg_api, key, _span("vague", gpu_type=None), _span("exact"), _span("vaguest", cluster_name=None, gpu_type=None)
    )
    body, customers = _report(client)
    assert body["cost_usd"] == pytest.approx(450, abs=0.02)
    assert all(c["cost_usd"] > 0 for c in customers.values())


def test_a_day_without_a_bill_is_reported(pg_api, team):
    client, key = team
    _send(pg_api, key, _span("acme"))
    body, _ = _report(client)
    assert (body["cost_usd"], body["days_without_cost"]) == (0, 1)


def test_teams_and_roles(pg_api, team):
    client, key = team
    _bill(pg_api, client.team_id, 100)
    _send(pg_api, key, _span("acme"))
    other = pg_api.signed_in("other-margins")
    assert _report(other)[1] == {}
    viewer = _make_viewer_of(pg_api, client.team_id)
    assert _report(viewer)[1]["acme"]["cost_usd"] == 100
    row = {"rows": [{"customer_id": "a", "month": "2026-01", "revenue_usd": "1"}]}
    assert viewer.put(f"{URL}/revenue", json=row).status_code == 403
    assert viewer.delete(f"{URL}/revenue", params={"customer_id": "a"}).status_code == 403
    price = {"model_name": "m", "input_usd_per_million": "1", "output_usd_per_million": "1"}
    assert viewer.put(f"{URL}/prices", json=price).status_code == 403
    assert viewer.delete(f"{URL}/prices", params={"model_name": "m"}).status_code == 403


@pytest.mark.parametrize(
    "row",
    [
        {"customer_id": " ", "month": "2026-01", "revenue_usd": "1"},
        {"customer_id": "a", "month": "2026-13", "revenue_usd": "1"},
        {"customer_id": "a", "month": "2026-01", "revenue_usd": "-1"},
        {"customer_id": "a", "month": "2026-01", "revenue_usd": "NaN"},
    ],
)
def test_bad_revenue_is_refused(team, row):
    assert team[0].put(f"{URL}/revenue", json={"rows": [row]}).status_code == 422


def test_sample_data_shows_a_customer_that_loses_money(pg_api):
    client = pg_api.signed_in("margin-sample")
    assert client.post("/api/v1/sample-data").status_code == 200
    body, customers = _report(client, start_date=str(TODAY - timedelta(days=30)), end_date=str(TODAY))
    assert body["customers"][0]["customer_id"] == "brightline"
    assert customers["brightline"]["status"] == "loss"
    assert {c["status"] for c in body["customers"]} == {"loss", "thin", "healthy"}
    assert body["margin_usd"] > 0
    assert client.delete("/api/v1/sample-data").status_code == 204
    assert _report(client, start_date=str(TODAY - timedelta(days=30)), end_date=str(TODAY))[1] == {}
    assert client.get(f"{URL}/prices").json() == []
