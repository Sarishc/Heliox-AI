"""A cloud sync files costs under the connection's own team, and imports every finished day exactly once."""

import asyncio
import threading
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import pytest
from sqlalchemy.orm import sessionmaker
from test_cloud_integrations_e2e import AWS_CONFIG, AZURE_CONFIG, GCP_CONFIG

import app.integrations.daily_costs as daily_costs
from app.integrations.base import IntegrationProvider, IntegrationStatus, IntegrationSyncError, SyncStatus
from app.integrations.daily_costs import SyncProgress, save_daily_costs
from app.integrations.models import IntegrationConnection, IntegrationSyncRun
from app.integrations.transient import is_transient
from app.integrations.providers import aws_cost_explorer, azure_cost_management, gcp_billing_bigquery
from app.models.cost import CostSnapshot
from app.models.team import Team
from app.services.integration_health import plain_error
from app.tasks import integration_tasks

NOW = datetime(2026, 5, 10, 15, 0, tzinfo=timezone.utc)


class Clock(datetime):
    current = NOW

    @classmethod
    def now(cls, tz=None):
        return cls.current if tz else cls.current.replace(tzinfo=None)


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    Clock.current = NOW
    monkeypatch.setattr(daily_costs, "datetime", Clock)
    monkeypatch.setattr(integration_tasks, "datetime", Clock)
    return Clock


@pytest.fixture
def teams(db_session, monkeypatch):
    """The connection's team, and another customer whose name contains the first one's cost tag."""
    sessions = sessionmaker(bind=db_session.connection(), join_transaction_mode="create_savepoint")
    for module in (aws_cost_explorer, gcp_billing_bigquery, azure_cost_management, integration_tasks):
        monkeypatch.setattr(module, "get_db", lambda: iter([sessions()]))
    mine, other = Team(name="Sync Owner"), Team(name="Acme ml-research GmbH")
    db_session.add_all([mine, other])
    db_session.commit()
    return mine.id, other.id


def _rows(db_session):
    db_session.expire_all()
    return {(row.team_id, row.date): row.cost_usd for row in db_session.query(CostSnapshot)}


def _sync(integration, team_id, last=None):
    return asyncio.run(integration.sync(team_id=str(team_id), progress=SyncProgress(last)))


class FakeCostExplorer:
    """Answers like Cost Explorer: one page per day, 10 dollars a day, the end day not included."""

    def __init__(self):
        self.requests = []
        self.amounts = {}  # days that cost something else

    def get_cost_and_usage(self, **kwargs):
        self.requests.append(kwargs)
        start = date.fromisoformat(kwargs["TimePeriod"]["Start"])
        end = date.fromisoformat(kwargs["TimePeriod"]["End"])
        assert start < end, "Cost Explorer refuses an empty period"
        day = start + timedelta(days=int(kwargs.get("NextPageToken", 0)))
        page = {
            "ResultsByTime": [
                {
                    "TimePeriod": {"Start": day.isoformat()},
                    "Groups": [
                        {
                            "Keys": ["Amazon Elastic Compute Cloud - Compute", "111122223333"],
                            "Metrics": {"UnblendedCost": {"Amount": self.amounts.get(day, "10"), "Unit": "USD"}},
                        }
                    ],
                }
            ]
        }
        if day + timedelta(days=1) < end:
            page["NextPageToken"] = str((day - start).days + 1)
        return page


@pytest.fixture
def cost_explorer(monkeypatch):
    fake = FakeCostExplorer()
    monkeypatch.setattr(aws_cost_explorer.boto3, "Session", lambda **_: SimpleNamespace(client=lambda *a, **k: fake))
    return fake


def test_window_holds_finished_days_only():
    today = NOW.date()
    assert SyncProgress(None).window() == (today - timedelta(days=30), today)
    assert SyncProgress(NOW - timedelta(days=2)).window() == (today - timedelta(days=2), today)
    assert SyncProgress(NOW - timedelta(hours=1)).window() is None
    # 20:00 on the 9th in New York is already the 10th in UTC
    assert SyncProgress(datetime(2026, 5, 9, 20, 0, tzinfo=timezone(timedelta(hours=-4)))).window() is None


def test_aws_tags_select_costs_but_never_the_team(db_session, teams, cost_explorer):
    mine, _ = teams
    config = {
        **AWS_CONFIG,
        "linked_account_ids": "111122223333",
        "cost_allocation_tag_key": "Team",
        "cost_allocation_tag_values": "ml-research",
    }
    _sync(aws_cost_explorer.AWSCostExplorerIntegration(config), mine, NOW - timedelta(days=3))

    assert {team for team, _ in _rows(db_session)} == {mine}
    assert cost_explorer.requests[0]["Filter"] == {
        "And": [
            {"Dimensions": {"Key": "LINKED_ACCOUNT", "Values": ["111122223333"]}},
            {"Tags": {"Key": "Team", "Values": ["ml-research"]}},
        ]
    }


def test_aws_reads_every_page(db_session, teams, cost_explorer):
    _sync(aws_cost_explorer.AWSCostExplorerIntegration(AWS_CONFIG), teams[0])
    rows = _rows(db_session)
    assert len(rows) == 30 and sum(rows.values()) == Decimal("300")


def test_gcp_costs_stay_with_the_connections_team(db_session, teams, monkeypatch):
    mine, _ = teams
    client = MagicMock()
    client.query.return_value.result.return_value = [
        SimpleNamespace(
            usage_date=date(2026, 5, 9),
            service_name="Compute Engine",
            sku_name="",
            project_id="p",
            team_label="ml-research",
            currency="USD",
            total_cost=10,
        )
    ]
    # A label key saved by an earlier version is ignored
    integration = gcp_billing_bigquery.GCPBillingBigQueryIntegration({**GCP_CONFIG, "label_key_for_team": "team"})
    monkeypatch.setattr(integration, "_get_bigquery_client", lambda: client)
    _sync(integration, mine)
    assert _rows(db_session) == {(mine, date(2026, 5, 9)): Decimal("10")}


def _azure(monkeypatch, *responses, subscriptions=None):
    """An Azure integration whose API gives these (status, body) answers; returns it and the calls made."""
    answers = []
    for status, body in responses:
        answer = MagicMock(status_code=status)
        answer.json.return_value = body
        answers.append(answer)
    post = AsyncMock(side_effect=answers)
    client = MagicMock()
    client.return_value.__aenter__.return_value.post = post
    monkeypatch.setattr(azure_cost_management.httpx, "AsyncClient", client)
    monkeypatch.setattr(azure_cost_management, "_get_access_token", lambda *a, **k: "token")
    config = {**AZURE_CONFIG, **({"subscription_ids": subscriptions} if subscriptions else {})}
    return azure_cost_management.AzureCostManagementIntegration(config), post


def _azure_page(day, cost, next_link=None):
    return {
        "properties": {
            "nextLink": next_link,
            "columns": [{"name": n} for n in ("Cost", "UsageDate", "ServiceName", "Currency")],
            "rows": [[cost, day, "Virtual Machines", "USD"]],
        }
    }


def test_azure_leaves_today_out_and_follows_pages(db_session, teams, monkeypatch):
    next_link = "https://management.azure.com/next?$skiptoken=abc"
    integration, post = _azure(
        monkeypatch, (200, _azure_page(20260508, 10, next_link)), (200, _azure_page(20260509, 20))
    )
    _sync(integration, teams[0], NOW - timedelta(days=2))

    assert post.await_args_list[0].kwargs["json"]["timePeriod"] == {"from": "2026-05-08", "to": "2026-05-09"}
    assert post.await_args_list[1].args[0] == next_link
    assert sum(_rows(db_session).values()) == Decimal("30")


def test_azure_never_sends_its_token_to_another_host(db_session, teams, monkeypatch):
    integration, post = _azure(monkeypatch, (200, _azure_page(20260508, 10, "https://management.azure.com.evil.test/")))
    with pytest.raises(IntegrationSyncError):
        _sync(integration, teams[0])
    assert post.await_count == 1
    assert _rows(db_session) == {}


def test_azure_saves_nothing_when_one_subscription_fails(db_session, teams, monkeypatch):
    """Saving the others would move the window on, and the failed subscription's days would never come."""
    subscriptions = [f"ffffffff-0000-1111-2222-33333333333{i}" for i in range(2)]
    integration, _ = _azure(
        monkeypatch,
        (200, _azure_page(20260509, 10)),
        (500, {"error": {"message": "try again later"}}),
        subscriptions=subscriptions,
    )
    with pytest.raises(IntegrationSyncError, match="try again later"):
        _sync(integration, teams[0])
    assert _rows(db_session) == {}


# ── The task: what a connection imports over several days ─────────────────────


@pytest.fixture
def run(db_session, teams, monkeypatch):
    connection = IntegrationConnection(
        team_id=teams[0],
        provider=IntegrationProvider.AWS,
        name="AWS",
        config_encrypted="x",
        status=IntegrationStatus.ACTIVE,
    )
    db_session.add(connection)
    db_session.commit()
    monkeypatch.setattr(
        integration_tasks, "get_encryption", lambda: SimpleNamespace(decrypt_config=lambda _: AWS_CONFIG)
    )

    def _run(status=SyncStatus.RUNNING):
        sync_run = IntegrationSyncRun(
            connection_id=connection.id, started_at=Clock.now(timezone.utc), status=status, triggered_by="manual"
        )
        db_session.add(sync_run)
        db_session.commit()
        integration_tasks.run_integration_sync(str(connection.id), str(sync_run.id))
        db_session.expire_all()
        return sync_run

    _run.connection = connection
    return _run


def test_repeated_syncs_count_every_day_once(db_session, run, cost_explorer, clock):
    for hours in (0, 1, 8, 12, 24, 25, 72):  # 8 hours later is 23:00, 12 is 03:00 the next day
        clock.current = NOW + timedelta(hours=hours)
        assert run().status == SyncStatus.SUCCESS

    rows = _rows(db_session)
    assert set(rows.values()) == {Decimal("10")}
    assert sorted(day for _, day in rows) == [date(2026, 4, 10) + timedelta(days=i) for i in range(33)]


def test_late_bill_for_a_recent_day_corrects_it(db_session, run, cost_explorer, clock):
    """Bills change for a day or two: the difference is added, and other amounts in the row stay."""
    late, gone = date(2026, 5, 9), date(2026, 5, 8)
    cost_explorer.amounts = {late: "1.234"}
    run()
    row = db_session.query(CostSnapshot).filter(CostSnapshot.date == late).one()
    row.cost_usd += 5  # from another connection of the team
    db_session.commit()
    first = run.connection.sync_runs[0].metrics_json["records_saved"]

    cost_explorer.amounts = {late: "20", gone: "0"}
    clock.current = NOW + timedelta(days=1)
    second = run()
    rows = {day: cost for (_, day), cost in _rows(db_session).items()}
    assert rows[late] == Decimal("25") and rows[gone] == 0 and rows[date(2026, 5, 10)] == 10
    assert (first, second.metrics_json["records_saved"]) == (30, 1)  # corrections are not metered again

    clock.current = NOW + timedelta(days=5)
    run()
    clock.current = NOW + timedelta(days=6)
    run()
    assert cost_explorer.requests[-1]["TimePeriod"]["Start"] == "2026-05-12"  # older days are final


def test_worker_that_dies_after_saving_costs_does_not_count_them_again(db_session, run, cost_explorer, monkeypatch):
    class Killed(BaseException):
        pass

    connector = aws_cost_explorer.AWSCostExplorerIntegration
    sync = connector.sync

    async def dies_afterwards(self, **kwargs):
        await sync(self, **kwargs)
        raise Killed

    monkeypatch.setattr(connector, "sync", dies_afterwards)
    with pytest.raises(Killed):
        run()
    monkeypatch.setattr(connector, "sync", sync)
    db_session.expire_all()
    run()
    rows = _rows(db_session)
    assert len(rows) == 30 and set(rows.values()) == {Decimal("10")}


def test_a_sync_that_lost_its_lock_saves_nothing(pg_api):
    """The lock is let go if the database drops its connection; the costs must still not be added twice."""
    team_id, day = UUID(pg_api.signed_in("owner").team_id), date(2026, 5, 9)
    with pg_api.session() as db:
        connection = IntegrationConnection(
            team_id=team_id, provider=IntegrationProvider.AWS, name="AWS", config_encrypted="x"
        )
        db.add(connection)
        db.commit()
        sync_run = IntegrationSyncRun(connection_id=connection.id, started_at=NOW, triggered_by="manual")
        db.add(sync_run)
        db.commit()
        # Both syncs started before the connection had any successful one
        save = partial(
            integration_tasks._save_progress,
            connection_id=connection.id,
            sync_run_id=sync_run.id,
            started_from=None,
        )

    def sync():
        with pg_api.session() as db:
            save_daily_costs(
                db,
                SyncProgress(save=save),
                team_id=team_id,
                provider="aws",
                window=(day, date(2026, 5, 10)),
                costs={(day, "ec2"): Decimal("10")},
                metrics={},
            )

    sync()
    with pytest.raises(IntegrationSyncError, match="finished meanwhile"):
        sync()
    with pg_api.session() as db:
        [row] = db.query(CostSnapshot).filter(CostSnapshot.team_id == team_id).all()
        assert row.cost_usd == Decimal("10")
        assert integration_tasks._remembered(db, connection.id)["costs"] == [["2026-05-09", "ec2", "10.00"]]


def test_an_overtaken_sync_leaves_the_connection_healthy(db_session, run, monkeypatch):
    async def overtaken(self, **kwargs):
        raise integration_tasks.SyncOvertaken("Another sync of this connection finished meanwhile")

    monkeypatch.setattr(aws_cost_explorer.AWSCostExplorerIntegration, "sync", overtaken)
    assert run().status == SyncStatus.FAILED
    assert run.connection.status == IntegrationStatus.ACTIVE and run.connection.last_error is None


def test_two_connections_adding_to_one_row_at_once_lose_nothing(pg_api, monkeypatch):
    """On PostgreSQL: the second sync starts while the first has written its costs but not committed them."""
    team_id = UUID(pg_api.signed_in("owner").team_id)
    window, day = (date(2026, 5, 9), date(2026, 5, 10)), date(2026, 5, 9)

    def save(progress):
        with pg_api.session() as db:
            costs = {(day, "ec2"): Decimal("10")}
            save_daily_costs(db, progress, team_id=team_id, provider="aws", window=window, costs=costs, metrics={})

    second = threading.Thread(target=save, args=(SyncProgress(),))

    def start_second(db, metrics):
        second.start()
        second.join(timeout=1)
        assert second.is_alive()  # it waits

    save(SyncProgress(save=start_second))
    second.join(timeout=10)
    with pg_api.session() as db:
        [row] = db.query(CostSnapshot).filter(CostSnapshot.team_id == team_id).all()
        assert row.cost_usd == Decimal("20")


def test_day_that_ends_during_a_sync_is_imported_by_the_next_one(db_session, run, cost_explorer, clock):
    clock.current = datetime(2026, 5, 10, 23, 59, tzinfo=timezone.utc)
    fetch = cost_explorer.get_cost_and_usage

    def slow(**kwargs):
        clock.current = datetime(2026, 5, 11, 0, 5, tzinfo=timezone.utc)
        return fetch(**kwargs)

    cost_explorer.get_cost_and_usage = slow
    run()
    assert date(2026, 5, 10) not in {day for _, day in _rows(db_session)}
    run()
    rows = _rows(db_session)
    assert date(2026, 5, 10) in {day for _, day in rows} and set(rows.values()) == {Decimal("10")}


def test_a_finished_run_delivered_again_does_nothing(db_session, run, cost_explorer):
    run(SyncStatus.SUCCESS)
    assert cost_explorer.requests == []


def test_second_sync_of_a_connection_at_the_same_time_is_refused(db_session, run, cost_explorer, monkeypatch):
    monkeypatch.setattr(integration_tasks, "try_lock", lambda key: (None, False))
    refused = run()
    assert refused.status == SyncStatus.FAILED and "already running" in refused.error
    assert cost_explorer.requests == []
    assert run.connection.status == IntegrationStatus.ACTIVE


def test_one_failed_sync_does_not_end_automatic_syncs(db_session, run, cost_explorer, clock, monkeypatch):
    cost_explorer.get_cost_and_usage = MagicMock(side_effect=RuntimeError("down"))
    assert run().status == SyncStatus.FAILED
    assert run.connection.status == IntegrationStatus.ERROR

    queued = []
    monkeypatch.setattr(integration_tasks.run_integration_sync, "delay", lambda cid, rid: queued.append(cid))
    integration_tasks.run_scheduled_syncs()
    assert queued == []  # its interval has not passed yet
    clock.current = NOW + timedelta(hours=2)
    integration_tasks.run_scheduled_syncs()
    assert queued == [str(run.connection.id)]


def _refused(integration, team_id, currency):
    with pytest.raises(IntegrationSyncError, match=f"billed in {currency}, not in US dollars") as refused:
        _sync(integration, team_id)
    assert "isn't billed in US dollars" in plain_error(str(refused.value))["message"]
    assert not is_transient(refused.value)  # trying again a minute later changes nothing


def test_a_euro_aws_account_is_refused_and_nothing_is_added(db_session, teams, cost_explorer, monkeypatch):
    answer = cost_explorer.get_cost_and_usage

    def last_day_in_euros(**kwargs):
        page = answer(**kwargs)
        if "NextPageToken" not in page:
            page["ResultsByTime"][0]["Groups"][0]["Metrics"]["UnblendedCost"]["Unit"] = "EUR"
        return page

    monkeypatch.setattr(cost_explorer, "get_cost_and_usage", last_day_in_euros)
    _refused(aws_cost_explorer.AWSCostExplorerIntegration(AWS_CONFIG), teams[0], "EUR")
    assert _rows(db_session) == {}  # not the 29 days in dollars either


def test_a_euro_gcp_account_is_refused_and_nothing_is_added(db_session, teams, monkeypatch):
    def row(currency):
        return SimpleNamespace(
            usage_date=NOW.date() - timedelta(days=1),
            service_name="Compute Engine",
            sku_name="",
            project_id="p",
            currency=currency,
            total_cost=10,
        )

    client = MagicMock()
    client.query.return_value.result.return_value = [row("USD"), row("EUR")]
    integration = gcp_billing_bigquery.GCPBillingBigQueryIntegration(GCP_CONFIG)
    monkeypatch.setattr(integration, "_get_bigquery_client", lambda: client)
    _refused(integration, teams[0], "EUR")
    assert _rows(db_session) == {}
    # Without this, one row could hold euros and dollars added together
    assert "project_id, currency" in client.query.call_args.args[0].split("GROUP BY")[1]


def _by_gpu(db_session):
    db_session.expire_all()
    totals = {}
    for row in db_session.query(CostSnapshot):
        totals[row.gpu_type] = totals.get(row.gpu_type, 0) + row.cost_usd
    return totals


def test_aws_files_gpu_machines_under_their_gpu(db_session, teams, cost_explorer, monkeypatch):
    """The bill has to meet the agent's data on the GPU type, or idle waste and cost per model stay empty."""

    def answer(**kwargs):
        cost_explorer.requests.append(kwargs)
        groups = [
            ("Amazon Elastic Compute Cloud - Compute", "p5.48xlarge", "700"),
            ("Amazon SageMaker", "ml.p5.48xlarge", "100"),
            ("Amazon Elastic Compute Cloud - Compute", "m5.large", "9"),
            ("EC2 - Other", "NoInstanceType", "1"),
        ]
        return {
            "ResultsByTime": [
                {
                    "TimePeriod": {"Start": kwargs["TimePeriod"]["Start"]},
                    "Groups": [
                        {"Keys": [service, kind], "Metrics": {"UnblendedCost": {"Amount": cost, "Unit": "USD"}}}
                        for service, kind, cost in groups
                    ],
                }
            ]
        }

    monkeypatch.setattr(cost_explorer, "get_cost_and_usage", answer)
    result = _sync(aws_cost_explorer.AWSCostExplorerIntegration(AWS_CONFIG), teams[0], NOW - timedelta(days=1))

    assert [group["Key"] for group in cost_explorer.requests[0]["GroupBy"]] == ["SERVICE", "INSTANCE_TYPE"]
    assert _by_gpu(db_session) == {"h100": Decimal("800"), "ec2": Decimal("10")}
    assert result["records_saved"] == 3  # metered by service and day, not by instance type


def test_gcp_files_gpu_skus_under_their_gpu(db_session, teams, monkeypatch):
    client = MagicMock()
    row = partial(
        SimpleNamespace,
        usage_date=date(2026, 5, 9),
        service_name="Compute Engine",
        project_id="p",
        team_label=None,
        currency="USD",
    )
    client.query.return_value.result.return_value = [
        row(sku_name="Nvidia Tesla A100 GPU running in Americas", total_cost=80),
        row(sku_name="A2 Instance Core running in Americas", total_cost=20),
        row(sku_name="N2 Instance Core running in Americas", total_cost=5),
    ]
    monkeypatch.setattr(gcp_billing_bigquery.bigquery, "Client", lambda **_: client)
    monkeypatch.setattr(
        gcp_billing_bigquery.service_account.Credentials, "from_service_account_info", lambda *a, **k: MagicMock()
    )
    result = _sync(gcp_billing_bigquery.GCPBillingBigQueryIntegration(GCP_CONFIG), teams[0], NOW - timedelta(days=1))
    assert _by_gpu(db_session) == {"a100": Decimal("100"), "compute-engine": Decimal("5")}
    assert result["records_saved"] == 1
    assert "sku.description" in client.query.call_args_list[-1].args[0]


def _azure_meter_page():
    return {
        "properties": {
            "columns": [{"name": n} for n in ("Cost", "UsageDate", "ServiceName", "MeterSubCategory", "Currency")],
            "rows": [
                [60, 20260509, "Virtual Machines", "NCadsA100v4 Series", "USD"],
                [4, 20260509, "Virtual Machines", "Dv5 Series", "USD"],
            ],
        }
    }


def test_azure_files_gpu_series_under_their_gpu(db_session, teams, monkeypatch):
    integration, post = _azure(monkeypatch, (200, _azure_meter_page()))
    assert _sync(integration, teams[0], NOW - timedelta(days=1))["records_saved"] == 1
    grouping = post.await_args_list[0].kwargs["json"]["dataset"]["grouping"]
    assert [g["name"] for g in grouping] == ["ServiceName", "MeterSubCategory"]
    assert _by_gpu(db_session) == {"a100": Decimal("60"), "azure_vm": Decimal("4")}


def test_azure_without_the_meter_still_imports_the_costs(db_session, teams, monkeypatch):
    integration, post = _azure(monkeypatch, (400, {"error": {"code": "BadRequest"}}), (200, _azure_page(20260509, 20)))
    _sync(integration, teams[0], NOW - timedelta(days=1))
    grouping = post.await_args_list[1].kwargs["json"]["dataset"]["grouping"]
    assert [g["name"] for g in grouping] == ["ServiceName", "Date"]
    assert _by_gpu(db_session) == {"azure_vm": Decimal("20")}


def test_costs_already_filed_under_the_service_move_to_the_gpu(db_session, teams):
    """The first sync after the change re-reads the recent days: their cost moves, and isn't counted twice."""
    day = date(2026, 5, 8)
    db_session.add(CostSnapshot(team_id=teams[0], date=day, provider="aws", gpu_type="ec2", cost_usd=Decimal("100")))
    db_session.commit()
    progress = SyncProgress(NOW, {"from": str(day), "costs": [[str(day), "ec2", "100"]]})
    save_daily_costs(
        db_session,
        progress,
        team_id=teams[0],
        provider="aws",
        window=(day, day + timedelta(days=1)),
        costs={(day, "h100"): Decimal("90"), (day, "ec2"): Decimal("10")},
        metrics={},
    )
    assert _by_gpu(db_session) == {"h100": Decimal("90"), "ec2": Decimal("10")}
