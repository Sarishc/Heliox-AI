"""HLX-106, HLX-030: a sync that hits a busy provider is tried again; one that never starts or never ends shows."""

from datetime import timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from botocore.exceptions import ClientError, EndpointConnectionError
from celery.exceptions import Reject
from fastapi.testclient import TestClient
from google.api_core.exceptions import Forbidden, ServiceUnavailable
from sqlalchemy.exc import OperationalError
from test_cloud_integrations_e2e import AWS_CONFIG
from test_cloud_sync_imports_once import NOW, _azure, _azure_page, _rows, clock, teams  # noqa: F401 - fixtures

from app.core.db import get_db
from app.core.security import create_access_token
from app.integrations.base import IntegrationProvider, IntegrationStatus, IntegrationSyncError, SyncStatus
from app.integrations.models import IntegrationConnection, IntegrationSyncRun
from app.integrations.transient import is_transient
from app.main import app
from app.models.team_member import TeamMember, TeamRole
from app.models.user import User
from app.services.integration_health import health_summary
from app.tasks import integration_tasks
from app.tasks.integration_tasks import SyncOvertaken, queue_sync, run_integration_sync

BUSY = (503, {"error": {"message": "busy"}})


@pytest.fixture
def connection(db_session, teams):  # noqa: F811
    made = IntegrationConnection(
        team_id=teams[0],
        provider=IntegrationProvider.AZURE,
        name="Azure",
        config_encrypted="x",
        status=IntegrationStatus.ACTIVE,
    )
    db_session.add(made)
    db_session.commit()
    return made


@pytest.fixture
def azure(monkeypatch):
    """The provider answers these, one after the other."""

    def answers(*responses):
        integration, post = _azure(monkeypatch, *responses)
        monkeypatch.setattr(
            integration_tasks, "get_encryption", lambda: SimpleNamespace(decrypt_config=lambda _: integration.config)
        )
        return post

    return answers


@pytest.fixture
def queued(monkeypatch):
    calls = []
    monkeypatch.setattr(run_integration_sync, "delay", lambda cid, rid: calls.append(rid))
    return calls


def _run(db_session, connection, **kwargs):
    run = IntegrationSyncRun(
        connection_id=connection.id, started_at=NOW, status=SyncStatus.RUNNING, triggered_by="manual", **kwargs
    )
    db_session.add(run)
    db_session.commit()
    return run


def _aws_error(code, status=400):
    return ClientError({"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}, "GetCostAndUsage")


@pytest.mark.parametrize(
    "error, expected",
    [
        (_aws_error("ThrottlingException"), True),
        (_aws_error("Whatever", 503), True),
        (_aws_error("AccessDeniedException"), False),
        (EndpointConnectionError(endpoint_url="https://ce.us-east-1.amazonaws.com"), True),
        (ServiceUnavailable("busy"), True),
        (Forbidden("no"), False),
        (httpx.ConnectTimeout("slow"), True),
        (OperationalError("select 1", {}, Exception("deadlock detected")), True),
        (ValueError("bad config"), False),
    ],
)
def test_only_errors_that_pass_by_themselves_are_transient(error, expected):
    assert is_transient(error) is expected
    assert is_transient(IntegrationSyncError("Sync failed", original_error=error)) is expected
    assert is_transient(SyncOvertaken("Another sync finished meanwhile")) is False


def test_a_transient_failure_is_retried_and_succeeds_once(db_session, teams, connection, azure):  # noqa: F811
    post = azure(BUSY, (200, _azure_page(20260509, 10)))
    run = _run(db_session, connection)

    run_integration_sync.apply((str(connection.id), str(run.id)))  # runs its retries at once

    db_session.expire_all()
    assert post.await_count == 2
    assert (run.status, run.attempt, run.error) == (SyncStatus.SUCCESS, 2, None)
    assert list(_rows(db_session).values()) == [10]
    assert (connection.status, connection.last_error) == (IntegrationStatus.ACTIVE, None)


def test_a_provider_that_stays_busy_fails_after_the_last_try(db_session, connection, azure):
    post = azure(*[BUSY] * 10)
    run = _run(db_session, connection)

    run_integration_sync.apply((str(connection.id), str(run.id)))

    db_session.expire_all()
    assert post.await_count == 4
    assert (run.status, run.attempt) == (SyncStatus.FAILED, 4)
    assert connection.status == IntegrationStatus.ERROR
    assert "busy" in connection.last_error


def test_a_refused_sync_is_not_retried(db_session, connection, azure):
    post = azure((403, {"error": {"message": "no access"}}), BUSY)
    run = _run(db_session, connection)

    run_integration_sync.apply((str(connection.id), str(run.id)))

    db_session.expire_all()
    assert post.await_count == 1
    assert run.status == SyncStatus.FAILED


def test_aws_waits_for_the_next_scheduled_sync(db_session, connection, monkeypatch):
    """Every Cost Explorer request is charged."""
    calls = []

    class Busy:
        def get_cost_and_usage(self, **_):
            calls.append(1)
            raise _aws_error("ThrottlingException")

    from app.integrations.providers import aws_cost_explorer

    monkeypatch.setattr(aws_cost_explorer.boto3, "Session", lambda **_: SimpleNamespace(client=lambda *a, **k: Busy()))
    monkeypatch.setattr(
        integration_tasks, "get_encryption", lambda: SimpleNamespace(decrypt_config=lambda _: AWS_CONFIG)
    )
    connection.provider = IntegrationProvider.AWS
    run = _run(db_session, connection)

    run_integration_sync.apply((str(connection.id), str(run.id)))

    db_session.expire_all()
    assert (len(calls), run.status) == (1, SyncStatus.FAILED)


def test_a_retry_that_cannot_be_queued_ends_the_run(db_session, connection, azure, monkeypatch):
    azure(BUSY)
    run = _run(db_session, connection)
    monkeypatch.setattr(
        run_integration_sync, "retry", lambda **_: (_ for _ in ()).throw(Reject("broker down", requeue=False))
    )

    run_integration_sync.apply((str(connection.id), str(run.id)))

    db_session.expire_all()
    assert (run.status, run.finished_at is not None) == (SyncStatus.FAILED, True)


def test_a_sync_that_keeps_losing_its_worker_ends(db_session, connection, azure):
    post = azure(BUSY)
    run = _run(db_session, connection, attempt=4)

    class Killed(BaseException):
        """What a worker that dies leaves behind: no handler runs."""

    post.side_effect = Killed
    with pytest.raises(Killed):
        integration_tasks._run_sync(str(connection.id), str(run.id), tries=0)
    db_session.expire_all()
    assert (run.status, run.attempt) == (SyncStatus.RUNNING, 5)

    run_integration_sync.apply((str(connection.id), str(run.id)))  # delivered again

    db_session.expire_all()
    assert post.await_count == 1
    assert (run.status, connection.status) == (SyncStatus.FAILED, IntegrationStatus.ERROR)
    assert run_integration_sync.acks_late and run_integration_sync.reject_on_worker_lost


def test_asking_again_replaces_a_sync_that_has_not_started(db_session, connection, queued):
    started = _run(db_session, connection, fetch_started_at=NOW)
    first = queue_sync(db_session, connection, "manual")
    second = queue_sync(db_session, connection, "manual")

    db_session.expire_all()
    assert [run.status for run in (started, first, second)] == [
        SyncStatus.RUNNING,
        SyncStatus.FAILED,
        SyncStatus.RUNNING,
    ]
    assert queued == [str(first.id), str(second.id)]


def test_asking_again_replaces_a_sync_that_waits_for_its_next_try(db_session, connection, azure, queued):
    post = azure((200, _azure_page(20260509, 10)))
    waiting = _run(db_session, connection, fetch_started_at=NOW, error="busy", attempt=1)
    newer = queue_sync(db_session, connection, "manual")

    run_integration_sync.apply((str(connection.id), str(waiting.id)), retries=1)  # its time came

    db_session.expire_all()
    assert post.await_count == 0
    assert (waiting.status, newer.status) == (SyncStatus.FAILED, SyncStatus.RUNNING)


def test_a_sync_replaced_while_a_worker_takes_it_does_not_run(db_session, connection, azure, monkeypatch):
    post = azure((200, _azure_page(20260509, 10)))
    run = _run(db_session, connection)

    original, worker = integration_tasks.null, next(integration_tasks.get_db())
    monkeypatch.setattr(integration_tasks, "get_db", lambda: iter([worker]))

    def replace_first():  # called while the worker builds the statement that starts the run
        worker.query(IntegrationSyncRun).update({"status": SyncStatus.FAILED}, synchronize_session=False)
        return original()

    monkeypatch.setattr(integration_tasks, "null", replace_first)
    run_integration_sync.apply((str(connection.id), str(run.id)))

    db_session.expire_all()
    assert post.await_count == 0
    assert (run.status, run.attempt) == (SyncStatus.FAILED, 0)


def test_a_database_outage_is_retried(monkeypatch):
    calls = []

    class Down:
        def query(self, *_):
            calls.append(1)
            raise OperationalError("select 1", {}, Exception("connection refused"))

        def rollback(self): ...

        def close(self): ...

    monkeypatch.setattr(integration_tasks, "get_db", lambda: iter([Down()]))
    monkeypatch.setattr(integration_tasks, "try_lock", lambda _: (None, True))
    missing = "00000000-0000-0000-0000-000000000001"
    run_integration_sync.apply((missing, missing))
    assert len(calls) == 5  # four tries, and closing the run after the last


def test_the_scheduler_closes_abandoned_runs(db_session, connection, queued):
    died = _run(db_session, connection, fetch_started_at=NOW)
    saved = _run(db_session, connection, fetch_started_at=NOW, finished_at=NOW)  # its costs are in
    fresh = _run(db_session, connection, fetch_started_at=NOW)
    died.started_at = saved.started_at = NOW - timedelta(hours=3)
    db_session.commit()

    integration_tasks.run_scheduled_syncs()

    db_session.expire_all()
    assert (died.status, died.error) == (SyncStatus.FAILED, "The sync never finished")
    assert saved.status == SyncStatus.SUCCESS
    assert saved.finished_at.replace(tzinfo=timezone.utc) == NOW
    assert fresh.status == SyncStatus.RUNNING
    assert queued == []  # the fresh one is still going


@pytest.mark.parametrize(
    "fields, minutes, expected",
    [
        ({}, 1, "queued"),
        ({}, 10, "waiting"),
        ({"fetch_started_at": NOW}, 3, "running"),
        ({"fetch_started_at": NOW, "error": "busy"}, 3, "retrying"),
    ],
)
def test_health_shows_the_sync_in_progress(db_session, connection, fields, minutes, expected):
    run = _run(db_session, connection, **fields)
    (health,) = health_summary(db_session, connection.team_id, NOW + timedelta(minutes=minutes))
    assert (health.sync, health.sync_since) == (expected, NOW)

    run.status = SyncStatus.SUCCESS
    db_session.commit()
    (health,) = health_summary(db_session, connection.team_id, NOW + timedelta(minutes=minutes))
    assert (health.sync, health.sync_since) == (None, None)


def test_a_manual_sync_says_when_it_could_not_be_queued(db_session, connection, monkeypatch):
    owner = User(email="owner@sync.test", hashed_password="x", is_active=True)
    db_session.add(owner)
    db_session.flush()
    db_session.add(TeamMember(team_id=connection.team_id, user_id=owner.id, role=TeamRole.OWNER))
    db_session.commit()

    def broker_down(*_):
        raise ConnectionError("no broker")

    monkeypatch.setattr(run_integration_sync, "delay", broker_down)
    app.dependency_overrides[get_db] = lambda: db_session
    try:
        response = TestClient(app).post(
            f"/api/v1/integrations/{connection.id}/sync",
            headers={
                "Authorization": f"Bearer {create_access_token({'sub': owner.email})}",
                "X-Team-Id": str(connection.team_id),
            },
        )
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 503
    assert "couldn't be started" in response.json()["message"]
    (run,) = db_session.query(IntegrationSyncRun)
    assert run.status == SyncStatus.FAILED
