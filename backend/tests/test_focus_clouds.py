"""GPU clouds that bill in FOCUS: every charge counts once, and what can't be priced is never left out silently."""

import asyncio
import csv
import gzip
import io
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest
from sqlalchemy.orm import sessionmaker

import app.integrations.daily_costs as daily_costs
from app.core.gpu_names import card_in, is_gpu
from app.integrations.base import IntegrationConfigError, IntegrationSyncError
from app.integrations.daily_costs import SyncProgress
from app.integrations.focus import FocusError, read_text
from app.integrations.providers import coreweave_usage, nebius_focus
from app.integrations.transient import is_transient
from app.models.cost import CostSnapshot
from app.models.team import Team

NOW = datetime(2026, 5, 10, 15, 0, tzinfo=timezone.utc)
D8, D9 = date(2026, 5, 8), date(2026, 5, 9)


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW


@pytest.fixture
def team(db_session, monkeypatch):
    monkeypatch.setattr(daily_costs, "datetime", Clock)
    sessions = sessionmaker(bind=db_session.connection(), join_transaction_mode="create_savepoint")
    for module in (nebius_focus, coreweave_usage):
        monkeypatch.setattr(module, "get_db", lambda: iter([sessions()]))
    team = Team(name="GPU cloud team")
    db_session.add(team)
    db_session.commit()
    return team.id


def _costs(db_session):
    db_session.expire_all()
    return {(r.provider, r.date, r.gpu_type): r.cost_usd for r in db_session.query(CostSnapshot)}


def _charge(cost="10", day=D8, hour=0, sku="NVIDIA H100 NVLink", **more):
    start = datetime(day.year, day.month, day.day, hour, tzinfo=timezone.utc)
    return {
        "ChargePeriodStart": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "ChargePeriodEnd": (start + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "BillingCurrency": "USD",
        "ChargeCategory": "Usage",
        "EffectiveCost": cost,
        "BilledCost": cost,
        "ProviderName": "Nebius",
        "ServiceCategory": "Compute",
        "SkuMeter": sku,
        "ResourceId": "vm-1",
        "CommitmentDiscountId": "",
        "CommitmentDiscountStatus": "",
        **more,
    }


def _csv(*rows):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


# ── Reading FOCUS ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "text, gpu",
    [
        ("gd-8xh100ib-i128", "h100"),
        ("gd-8xa100-i128", "a100"),
        ("gd-1xgh200", "gh200"),
        ("gd-8xl40s-i128", "l40s"),
        ("NVIDIA® H200 NVLink with Intel Sapphire Rapids", "h200"),
        ('{"GpuType": "B200"}', "b200"),
        ("cd-gp-a192-genoa", None),
        ("bucket-ah100b", None),
        ("$0.2688 per On Demand Linux t4g.2xlarge Instance Hour", None),  # CPUs only
        ("NVIDIA T4G", "t4g"),
        (None, None),
    ],
)
def test_finds_the_card_in_a_sku(text, gpu):
    assert card_in(text) == gpu


def test_counts_amortised_usage_by_day_and_gpu():
    rows = [
        _charge("10"),
        _charge("5", hour=1),
        _charge("0", hour=2, BilledCost="700", ChargeCategory="Purchase"),  # paid up front, spread over usage
        _charge("3", hour=3, ChargeCategory="Tax"),
        _charge("-4", hour=4, ChargeCategory="Credit"),
        _charge("-2", hour=5, ChargeClass="Correction"),
        _charge("1", sku="Network SSD", ServiceCategory="Storage"),
        _charge("2", sku="CPU preset 16vcpu"),
        _charge("7", day=D9, ProviderName="Lambda Labs, Inc.", SkuMeter="8x A100"),
        _charge("6", day=D9, ProviderName="AWS", SkuMeter="BoxUsage:p5.48xlarge"),
    ]
    header = {name: "" for row in rows for name in row}
    charges = read_text(_csv(*[{**header, **row} for row in rows]))
    assert charges.daily_costs() == {
        ("nebius", D8, "h100"): 13,
        ("nebius", D8, "other"): 1,
        ("nebius", D8, "compute"): 2,
        ("lambda", D9, "a100"): 7,
        ("aws", D9, "h100"): 6,
    }
    assert charges.left_out == -1
    assert not is_gpu("compute") and not is_gpu("other")


@pytest.mark.parametrize(
    "change, words",
    [
        ({"ChargePeriodStart": "yesterday"}, "isn't a date"),
        ({"EffectiveCost": "ten"}, "isn't a number"),
        ({"EffectiveCost": "NaN"}, "isn't a number"),
    ],
)
def test_a_broken_file_is_refused_as_a_whole(change, words):
    with pytest.raises(FocusError, match=words):
        read_text(_csv(_charge(), {**_charge(hour=1), **change}))


def test_a_file_without_costs_is_refused():
    row = _charge()
    del row["EffectiveCost"], row["BilledCost"]
    with pytest.raises(FocusError, match="EffectiveCost"):
        read_text(_csv(row))


# ── Nebius ─────────────────────────────────────────────────────────────────────

NEBIUS = {"bucket": "billing", "region": "eu-north1", "access_key_id": "id", "secret_access_key": "secret"}


class Bucket:
    def __init__(self):
        self.files = []

    def add(self, key, text, at):
        data = text.encode()
        self.files.append((key, gzip.compress(data) if key.endswith(".gz") else data, at))

    def get_paginator(self, name):
        return self

    def paginate(self, Bucket, Prefix):
        found = [{"Key": k, "LastModified": at} for k, _, at in self.files if k.startswith(Prefix)]
        return [{"Contents": found[:1]}, {"Contents": found[1:]}]

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(next(data for key, data, _ in self.files if key == Key))}


@pytest.fixture
def bucket(monkeypatch):
    bucket = Bucket()
    monkeypatch.setattr(nebius_focus.boto3, "client", lambda *a, **k: bucket)
    return bucket


def _run(integration, team_id, **progress):
    return asyncio.run(integration.sync(str(team_id), SyncProgress(**progress)))


def test_nebius_files_that_repeat_or_continue_each_other_count_once(db_session, team, bucket):
    first, second = _charge("10"), _charge("20", hour=1)
    bucket.add("exp/a.csv", _csv(first), NOW - timedelta(hours=30))
    bucket.add("exp/b.csv.gz", _csv(first, second), NOW - timedelta(hours=29))  # repeats and continues
    bucket.add("exp/c.csv", _csv(_charge("12"), _charge("1", day=D9)), NOW - timedelta(hours=2))  # corrects the first
    bucket.add("exp/d.csv", _csv(_charge("99", day=NOW.date())), NOW)  # today isn't finished
    bucket.add("other/e.csv", _csv(_charge("500")), NOW)
    integration = nebius_focus.NebiusIntegration({**NEBIUS, "prefix": "/exp/"})
    metrics = _run(integration, team)
    assert _costs(db_session) == {("nebius", D8, "h100"): 32, ("nebius", D9, "h100"): 1}
    _run(integration, team, last_successful_sync_at=NOW - timedelta(days=1), remembered=metrics["recent"])
    assert _costs(db_session) == {("nebius", D8, "h100"): 32, ("nebius", D9, "h100"): 1}


def test_the_same_charge_on_two_lines_of_a_file_adds_up(db_session, team, bucket):
    bucket.add("a.csv", _csv(_charge("10"), _charge("10")), NOW)
    _run(nebius_focus.NebiusIntegration(NEBIUS), team)
    assert _costs(db_session) == {("nebius", D8, "h100"): 20}


@pytest.mark.parametrize("case, words", [("euro", "not in US dollars"), ("empty", "no new export"), ("huge", "larger")])
def test_nebius_saves_nothing_when_something_is_off(db_session, team, bucket, monkeypatch, case, words):
    if case != "empty":
        bucket.add("a.csv", _csv(_charge(), _charge(hour=1, BillingCurrency="EUR" if case == "euro" else "USD")), NOW)
    if case == "huge":
        monkeypatch.setattr(nebius_focus, "MAX_BYTES", 100)
    with pytest.raises(IntegrationSyncError, match=words):
        _run(nebius_focus.NebiusIntegration(NEBIUS), team)
    assert _costs(db_session) == {}


@pytest.mark.parametrize("region", ["evil.example/", "eu-north1.evil.com#", "", "EU-NORTH1"])
def test_the_key_only_goes_to_nebius(region):
    with pytest.raises(IntegrationConfigError):
        nebius_focus.NebiusIntegration({**NEBIUS, "region": region})


def test_nebius_check_says_what_is_missing(bucket):
    check = nebius_focus.NebiusIntegration(NEBIUS).health
    assert "no CSV file" in asyncio.run(check())["message"]
    bucket.add("a.csv", "a,b\n1,2\n", NOW)
    assert "FOCUS" in asyncio.run(check())["message"]
    bucket.add("b.csv", _csv(_charge()), NOW + timedelta(hours=1))
    assert asyncio.run(check())["status"] == "healthy"


# ── CoreWeave ──────────────────────────────────────────────────────────────────

COREWEAVE = {"api_token": "token", "gpu_hour_prices": "h100 4.00\nh100 reservation 2.50"}


def _usage(hours, plan="On-Demand", sku="gd-8xh100ib-i128", unit="GPU-Hours", day=D8, **more):
    base = {"ChargePeriodStart": f"{day}T05:00:00Z", "SkuId": sku, "ConsumedUnit": unit, "PricingQuantity": hours}
    return {**base, "x_CapacityPlan": plan, "ChargeCategory": "Usage", **more}


@pytest.fixture
def coreweave(monkeypatch):
    """Answers with two pages, whatever is asked."""
    state = {"rows": [], "status": 200, "asked": []}

    def answer(request):
        state["asked"].append(request)
        if state["status"] != 200:
            return httpx.Response(state["status"], json={})
        second = "page_token" in request.url.params
        rows = state["rows"][1:] if second else state["rows"][:1]
        return httpx.Response(200, json={"data": rows, "next_page_token": None if second else "2"})

    real = httpx.Client
    monkeypatch.setattr(coreweave_usage.httpx, "Client", lambda **k: real(transport=httpx.MockTransport(answer), **k))
    return state


def test_coreweave_prices_gpu_hours_by_plan(db_session, team, coreweave):
    coreweave["rows"] = [_usage(8), _usage(16, plan="Reservation"), _usage(500, unit="vCPU-Hours"), _usage(0, day=D9)]
    _run(coreweave_usage.CoreWeaveIntegration(COREWEAVE), team, last_successful_sync_at=NOW - timedelta(days=2))
    assert _costs(db_session) == {("coreweave", D8, "h100"): Decimal("72.00")}  # 8 x 4 + 16 x 2.50
    request = coreweave["asked"][0]
    assert request.url.host == "api.coreweave.com" and request.headers["authorization"] == "Bearer token"
    assert request.url.params["start_time"] == "2026-05-08T00:00:00Z"
    assert request.url.params["end_time"] == "2026-05-10T00:00:00Z"


def test_coreweave_uses_an_amount_when_it_sends_one(db_session, team, coreweave):
    coreweave["rows"] = [_usage(8, EffectiveCost="30.5", BillingCurrency="USD")]
    _run(coreweave_usage.CoreWeaveIntegration(COREWEAVE), team, last_successful_sync_at=NOW - timedelta(days=2))
    assert _costs(db_session) == {("coreweave", D8, "h100"): Decimal("30.50")}


def test_a_gpu_without_a_price_stops_the_import(db_session, team, coreweave):
    coreweave["rows"] = [_usage(8), _usage(8, sku="gd-8xh200ib-i128")]
    integration = coreweave_usage.CoreWeaveIntegration(COREWEAVE)
    with pytest.raises(IntegrationSyncError, match="H200"):
        _run(integration, team)
    assert _costs(db_session) == {}
    assert "H200" in asyncio.run(integration.health())["message"]


@pytest.mark.parametrize(
    "status, words, again", [(401, "token", False), (403, "Billing Viewer", False), (503, "503", True)]
)
def test_coreweave_says_why_it_refused(team, coreweave, status, words, again):
    coreweave["status"] = status
    with pytest.raises(IntegrationSyncError, match=words) as failed:
        _run(coreweave_usage.CoreWeaveIntegration(COREWEAVE), team)
    assert is_transient(failed.value) is again


@pytest.mark.parametrize("text", ["", "h100", "h100 free", "h100 -1", "h100 monthly 3", "h100 nan"])
def test_prices_must_be_readable(text):
    with pytest.raises(IntegrationConfigError):
        coreweave_usage.CoreWeaveIntegration({"api_token": "t", "gpu_hour_prices": text})


# ── What a real bill holds: the FinOps Foundation's sample of 100,000 charges ───


def test_the_word_null_is_not_a_reservation():
    bill = read_text(_csv(_charge("5", CommitmentDiscountId="NULL", CommitmentDiscountName="NULL")))
    assert [(c.commitment_id, c.commitment_name, c.cost) for c in bill] == [(None, None, Decimal(5))]


@pytest.mark.parametrize(
    "description, gpu",
    [
        ("Premium SSD Managed Disks - P4 LRS - US East", "compute"),
        ("$0.2688 per On Demand Linux t4g.2xlarge Instance Hour", "compute"),
        ("$1.14 per On Demand Linux g3.4xlarge Instance Hour", "m60"),
        ("$1.624 per On Demand Linux g5.4xlarge Instance Hour", "a10g"),
    ],
)
def test_reads_the_gpu_from_real_descriptions(description, gpu):
    provider = "Microsoft" if "SSD" in description else "AWS"
    bill = read_text(_csv(_charge("5", ProviderName=provider, SkuMeter="", ChargeDescription=description)))
    assert [c.gpu_type for c in bill] == [gpu]


def test_a_free_line_may_leave_out_its_currency_but_a_priced_one_may_not():
    assert read_text(_csv(_charge("5"), _charge("0", hour=1, BillingCurrency=""))).currencies == {"USD"}
    assert read_text(_csv(_charge("5"), _charge("1", hour=1, BillingCurrency=""))).currencies == {"USD", ""}


# ── Uploading a FOCUS file from any cloud ──────────────────────────────────────


def test_a_focus_file_can_be_uploaded_twice(pg_api):
    client = pg_api.signed_in("focus-upload")
    assert client.post("/api/v1/teams/", json={"name": "Focus upload"}).status_code in (200, 201, 400, 409)

    def upload(text):
        return client.post("/api/v1/costs/import-csv", files={"file": ("bill.csv", text, "text/csv")})

    bill = _csv(_charge("10.004"), _charge("5", hour=1), _charge("7", day=D9, ProviderName="Crusoe"))
    first = upload(bill)
    assert first.status_code == 200, first.text
    assert (first.json()["imported"], first.json()["rejected_count"]) == (2, 0)
    assert upload(bill).json()["updated"] == 2
    refused = upload(_csv(_charge(BillingCurrency="EUR")))
    assert refused.status_code == 400 and "EUR" in refused.text


def test_says_so_when_a_day_had_more_refunds_than_costs(pg_api):
    client = pg_api.signed_in("focus-refund")
    assert client.post("/api/v1/teams/", json={"name": "Focus refund"}).status_code in (200, 201, 400, 409)
    bill = _csv(_charge("10"), _charge("4", day=D9), _charge("-6.5", day=D9, hour=1))
    done = client.post("/api/v1/costs/import-csv", files={"file": ("bill.csv", bill, "text/csv")}).json()
    assert (done["imported"], done["refunds_left_out_usd"]) == (1, 2.5)


def test_a_big_bill_can_be_uploaded_compressed(pg_api, monkeypatch):
    from app.api.routes import costs

    client = pg_api.signed_in("focus-gzip")
    assert client.post("/api/v1/teams/", json={"name": "Focus gzip"}).status_code in (200, 201, 400, 409)

    def upload(content):
        return client.post("/api/v1/costs/import-csv", files={"file": ("bill.csv.gz", content, "application/gzip")})

    packed = gzip.compress(_csv(_charge("10"), _charge("5", hour=1)).encode())
    assert upload(packed).json()["imported"] == 1
    damaged = upload(packed[:-12])
    assert damaged.status_code == 400 and "damaged" in damaged.text
    monkeypatch.setattr(costs, "CSV_IMPORT_MAX_UNPACKED_BYTES", 100)
    too_big = upload(packed)
    assert too_big.status_code == 413 and "no day is in two files" in too_big.text


def test_new_clouds_can_be_checked_and_connected(pg_api, coreweave, monkeypatch):
    from app.tasks import integration_tasks

    monkeypatch.setattr(integration_tasks.run_integration_sync, "delay", lambda *a, **k: None)
    client = pg_api.signed_in("focus-connect")
    test = client.post("/api/v1/integrations/test", json={"provider": "coreweave", "config": COREWEAVE})
    assert test.status_code == 200 and test.json()["valid"] is True, test.text
    bad = client.post("/api/v1/integrations/test", json={"provider": "nebius", "config": {}})
    assert bad.status_code == 400
    made = client.post(
        "/api/v1/integrations/connect", json={"provider": "coreweave", "name": "CoreWeave", "config": COREWEAVE}
    )
    assert made.status_code == 201, made.text
    assert made.json()["config"]["api_token"] != "token"
