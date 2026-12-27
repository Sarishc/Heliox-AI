"""Prepaid GPUs: each reserved hour is counted as working, idle or unused, and never guessed."""

import uuid
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal

import pytest
from test_focus_clouds import _charge, _csv
from test_onboarding_data_received import _welcome
from test_rbac_viewer_matrix import _make_viewer_of

from app.models.cost import UsageSnapshot
from app.models.gpu_reservation import GpuReservation, ReservationDay
from app.models.job import Job
from app.services.reservations import today_utc, warnings
from app.tasks import reservation_tasks

URL = "/api/v1/reservations"
TODAY = today_utc()


def ago(days):
    return TODAY - timedelta(days=days)


@pytest.fixture
def team(pg_api):
    client = pg_api.signed_in("reserved")
    _welcome(client)
    return client


def _add(client, expect=201, **changes):
    body = {
        "name": "Block",
        "provider": "AWS",
        "gpu_type": "NVIDIA H100",
        "gpu_count": 4,
        "usd_per_gpu_hour": "2.50",
        "starts_on": str(ago(400)),
        "ends_on": str(TODAY + timedelta(days=100)),
        **changes,
    }
    res = client.post(URL, json=body)
    assert res.status_code == expect, res.text
    return res.json()


def _store(pg_api, client, *rows):
    with pg_api.session() as db:
        for row in rows:
            row.team_id = uuid.UUID(client.team_id)
            db.add(row)
        db.commit()


def _ran(day, on, busy, provider="aws", gpu_type="h100", project="p"):
    return UsageSnapshot(
        date=day,
        provider=provider,
        gpu_type=gpu_type,
        environment="prod",
        project=project,
        gpu_hours=Decimal(str(busy)),
        allocated_gpu_hours=Decimal(str(on)),
    )


def _report(client, days=1):
    res = client.get(URL, params={"start_date": str(ago(days)), "end_date": str(ago(1))})
    assert res.status_code == 200, res.text
    return res.json()


def _split(r):
    return r["paid_usd"], r["working_usd"], r["idle_usd"], r["unused_usd"], r["not_measured_usd"]


def test_splits_what_was_paid_into_working_idle_and_unused(pg_api, team):
    _add(team)
    _store(pg_api, team, _ran(ago(1), 72, 48))  # 3 of 4 GPUs on all day, busy two thirds of the time
    found = _report(team)["reservations"][0]
    assert _split(found) == (240.0, 120.0, 60.0, 60.0, 0.0)
    assert (found["measured_by"], found["unused_pct"], found["gpu_type"], found["provider"]) == (
        "machines",
        25.0,
        "h100",
        "aws",
    )


def test_more_than_reserved_never_counts_twice(pg_api, team):
    _add(team, name="A", starts_on=str(ago(300)))
    _add(team, name="B", starts_on=str(ago(200)))
    _store(pg_api, team, _ran(ago(1), 120, 60))  # five GPUs for two blocks of four
    found = {r["name"]: _split(r) for r in _report(team)["reservations"]}
    assert found == {"A": (240.0, 120.0, 120.0, 0.0, 0.0), "B": (240.0, 30.0, 30.0, 180.0, 0.0)}


def test_silence_means_unused_only_where_the_agent_reports(pg_api, team):
    _add(team)
    _add(team, name="Elsewhere", provider="gcp")
    _store(
        pg_api,
        team,
        _ran(ago(20), 96, 96),  # the agent covered these machines before
        _ran(ago(2), 24, 24, gpu_type="a100"),  # and still reports on this cloud
    )
    found = {r["name"]: r for r in _report(team, 3)["reservations"]}
    assert _split(found["Block"]) == (720.0, 0.0, 0.0, 240.0, 480.0)
    assert found["Elsewhere"]["measured_by"] is None and found["Elsewhere"]["unused_pct"] is None
    assert _split(found["Elsewhere"]) == (720.0, 0.0, 0.0, 0.0, 720.0)


def test_jobs_count_across_midnight_when_no_machine_reports(pg_api, team):
    _add(team)
    begun = datetime.combine(ago(2), time(18), tzinfo=timezone.utc)
    job = dict(job_id="j", model_name="m", provider="aws", gpu_type="H100", status="completed", gpu_count=4)
    _store(pg_api, team, Job(**job, start_time=begun, end_time=begun + timedelta(hours=12)))
    found = _report(team, 2)["reservations"][0]
    assert [(d["working_usd"], d["unused_usd"]) for d in found["days"]] == [(60.0, 180.0), (60.0, 180.0)]
    assert found["measured_by"] == "jobs"


def test_counts_only_the_days_it_covers(pg_api, team):
    _add(team, starts_on=str(ago(3)), ends_on=str(ago(2)))
    found = _report(team, 10)["reservations"][0]
    assert (found["paid_usd"], found["days_left"], len(found["days"])) == (480.0, -2, 2)


@pytest.mark.parametrize(
    "change",
    [
        {"gpu_type": "compute"},
        {"gpu_type": " "},
        {"gpu_count": 0},
        {"usd_per_gpu_hour": "0"},
        {"ends_on": str(ago(500))},
    ],
)
def test_refuses_what_makes_no_sense(team, change):
    _add(team, expect=422, **change)


def test_a_bill_says_what_was_used(pg_api, team):
    commitment = {"CommitmentDiscountId": "res/abc", "CommitmentDiscountName": "Yearly", "ServiceCategory": "Compute"}
    used = {**commitment, "CommitmentDiscountStatus": "Used"}
    unused = {**commitment, "CommitmentDiscountStatus": "Unused", "SkuMeter": "Commitment"}
    rows = [
        _charge("70", day=ago(2), **used),
        _charge("30", day=ago(2), hour=1, **unused),
        _charge("0", day=ago(2), hour=2, **{**used, "ChargeCategory": "Purchase", "BilledCost": "900"}),
        _charge("9", day=ago(2), **{**used, "CommitmentDiscountId": "cpu", "SkuMeter": "CPU"}),
        _charge("5", day=ago(2), CommitmentDiscountName=""),
    ]
    for _ in range(2):  # a second upload changes nothing
        res = team.post("/api/v1/costs/import-csv", files={"file": ("b.csv", _csv(*rows), "text/csv")})
        assert res.status_code == 200, res.text
    (found,) = _report(team, 5)["reservations"]
    assert _split(found) == (100.0, 70.0, 0.0, 30.0, 0.0)
    assert (found["name"], found["gpu_type"], found["from_bill"], found["measured_by"]) == (
        "Yearly",
        "h100",
        True,
        "bill",
    )
    assert team.delete(f"{URL}/{found['id']}").status_code == 409


def test_only_the_own_team_and_its_admins(pg_api, team):
    made = _add(team)["id"]
    other = pg_api.signed_in("reserved-other")
    _welcome(other)
    assert _report(other)["reservations"] == []
    assert other.delete(f"{URL}/{made}").status_code == 404
    viewer = _make_viewer_of(pg_api, team.team_id)
    assert _report(viewer)["can_manage"] is False
    assert viewer.delete(f"{URL}/{made}").status_code == 403
    assert team.delete(f"{URL}/{made}").status_code == 204
    assert _report(team)["reservations"] == []


def test_warns_once_a_week_and_only_about_what_is_measured(pg_api, team, monkeypatch):
    team_id = uuid.UUID(team.team_id)
    _add(team, ends_on=str(TODAY + timedelta(days=20)))
    _add(team, name="Unknown", provider="gcp")
    _store(pg_api, team, *[_ran(ago(day), 48, 48) for day in range(1, 8)])
    sent = []

    async def notice(db, team, **message):
        if team == team_id:
            sent.append(message["lines"])
        return delivered

    monkeypatch.setattr(reservation_tasks, "send_team_notice", notice)
    monkeypatch.setattr(reservation_tasks, "SessionLocal", pg_api.session)
    check = getattr(reservation_tasks.check_reservations, "__wrapped__", reservation_tasks.check_reservations)
    delivered = False
    check()
    delivered = True
    check()  # the first one wasn't delivered
    check()
    assert len(sent) == 2 and sent[0] == sent[1]
    assert sent[0][0] == "Block (4 x H100 on aws): 50% unused in the last 7 days, $840 lost"
    assert "ends on" in sent[0][1] and len(sent[0]) == 2
    with pg_api.session() as db:
        assert [kind for _, kind, _ in warnings(db, team_id, TODAY + timedelta(days=1))] == []


def test_sample_reservations_come_and_go(pg_api):
    client = pg_api.signed_in("reserved-sample")
    _welcome(client)
    assert client.post("/api/v1/sample-data").status_code in (200, 201)
    found = {r["name"]: r for r in _report(client, 30)["reservations"]}
    assert 25 < found["Training block"]["unused_pct"] < 40
    assert found["Ranking servers"]["unused_pct"] < 3 and found["Ranking servers"]["days_left"] == 24
    _add(client)
    assert [r["name"] for r in _report(client)["reservations"]] == ["Block"]
    with pg_api.session() as db:
        assert db.query(GpuReservation).filter_by(team_id=uuid.UUID(client.team_id)).count() == 1
        assert db.query(ReservationDay).filter_by(team_id=uuid.UUID(client.team_id)).count() == 0
