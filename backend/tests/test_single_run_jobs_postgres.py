"""HLX-104: a scheduled job never overlaps itself, so a slow tick cannot repeat alerts or rows.

Runs real concurrent ticks on PostgreSQL. Needs a disposable server: set
HELIOX_MIGRATION_TEST_SERVER_URL to any database on it; a fresh database is created and dropped.
"""

import os
import threading
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core import single_run as single_run_module
from app.core.single_run import SKIPPED, single_run
from app.integrations.base import IntegrationProvider, IntegrationStatus, SyncStatus
from app.integrations.models import IntegrationConnection, IntegrationSyncRun
from app.models.budget import BudgetEnvironment, BudgetEvent, BudgetPolicy
from app.models.team import Team
from app.services.budget_guardrails import BudgetGuardrailsService
from app.tasks import budget_tasks, integration_tasks
from conftest import _postgres_engine

SERVER_URL = os.environ.get("HELIOX_MIGRATION_TEST_SERVER_URL")
if os.environ.get("HELIOX_REQUIRE_POSTGRES_TESTS") == "1" and not SERVER_URL:
    raise RuntimeError("HELIOX_REQUIRE_POSTGRES_TESTS=1 but HELIOX_MIGRATION_TEST_SERVER_URL is not set")

pytestmark = pytest.mark.skipif(not SERVER_URL, reason="HELIOX_MIGRATION_TEST_SERVER_URL not set")


@pytest.fixture(scope="module")
def pg_engine():
    yield from _postgres_engine(SERVER_URL)


@pytest.fixture
def sessions(pg_engine, monkeypatch):
    """Point the jobs and the lock at the throwaway database; leave it empty afterwards."""
    factory = sessionmaker(bind=pg_engine, autoflush=False, expire_on_commit=False)

    def _get_db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    monkeypatch.setattr(single_run_module, "engine", pg_engine)
    monkeypatch.setattr(budget_tasks, "SessionLocal", factory)
    monkeypatch.setattr(integration_tasks, "get_db", _get_db)
    yield factory
    with pg_engine.begin() as conn:
        conn.execute(text("TRUNCATE teams CASCADE"))


def _team(db, name="Single Run"):
    team = Team(name=name)
    db.add(team)
    db.commit()
    return team


def test_two_concurrent_ticks_send_one_alert(sessions, monkeypatch):
    with sessions() as db:
        team = _team(db)
        db.add(
            BudgetPolicy(
                team_id=team.id,
                environment=BudgetEnvironment.prod,
                monthly_budget_usd=Decimal("100"),
                alert_thresholds=[1.0],
            )
        )
        db.commit()

    sending, release, sent = threading.Event(), threading.Event(), []

    def slow_slack(*args, **kwargs):
        sent.append("slack")
        sending.set()
        assert release.wait(20)
        return True

    monkeypatch.setattr(BudgetGuardrailsService, "_mtd_spend", lambda self, *a: 150.0)
    monkeypatch.setattr(BudgetGuardrailsService, "_forecast_remaining_spend", lambda self, *a: [])
    monkeypatch.setattr(BudgetGuardrailsService, "_get_team_webhook", lambda self, team_id: "https://example.invalid/x")
    monkeypatch.setattr(BudgetGuardrailsService, "_get_team_email_config", lambda self, team_id: ([], False))
    monkeypatch.setattr(BudgetGuardrailsService, "_send_budget_alert", staticmethod(slow_slack))

    first = threading.Thread(target=budget_tasks.budget_guardrails_tick)
    first.start()
    try:
        assert sending.wait(20)  # the first tick is inside its Slack call
        second = threading.Thread(target=budget_tasks.budget_guardrails_tick)
        second.start()
        second.join(5)
        overlapped = second.is_alive()
    finally:
        release.set()
        first.join(20)
    second.join(20)

    assert not overlapped
    assert sent == ["slack"]
    with sessions() as db:
        assert db.query(BudgetEvent).count() == 1


def test_lock_is_released_after_success_and_after_failure(sessions):
    calls = []

    @single_run("test.release")
    def job(fail):
        calls.append(fail)
        if fail:
            raise ValueError("boom")
        return "done"

    assert job(False) == "done"
    with pytest.raises(ValueError):
        job(True)
    assert job(False) == "done"
    with pytest.raises(ValueError):
        job(True)
    assert calls == [False, True, False, True]


def test_different_jobs_and_different_arguments_do_not_block_each_other(sessions):
    @single_run("test.backfill")
    def backfill(day, then=None):
        return then() if then else day

    @single_run("test.other")
    def other():
        return "other"

    assert backfill("2026-01-01", then=lambda: backfill("2026-01-02")) == "2026-01-02"
    assert backfill("2026-01-01", then=other) == "other"


def test_overlapping_run_of_the_same_job_is_skipped(sessions):
    @single_run("test.overlap")
    def job():
        return inner()

    def inner():
        return job()

    assert job() == SKIPPED


def test_job_result_survives_losing_the_lock_connection(sessions, pg_engine):
    """The job already did its work, so a dropped lock connection must not fail (and retry) it."""

    @single_run("test.lost")
    def job():
        with pg_engine.connect() as conn:
            conn.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_locks"
                    " WHERE locktype = 'advisory' AND pid <> pg_backend_pid()"
                    " AND database = (SELECT oid FROM pg_database WHERE datname = current_database())"
                )
            )
        return "done"

    assert job() == "done"


def _connection(db, team, name, **kwargs):
    connection = IntegrationConnection(
        team_id=team.id,
        provider=IntegrationProvider.AWS,
        name=name,
        config_encrypted="x",
        status=IntegrationStatus.ACTIVE,
        sync_interval_minutes=60,
        **kwargs,
    )
    db.add(connection)
    db.commit()
    return connection


@pytest.fixture
def queued(monkeypatch):
    calls = []
    monkeypatch.setattr(integration_tasks.run_integration_sync, "delay", lambda cid, rid: calls.append(cid))
    return calls


def test_due_connections_sync_again_after_their_first_sync(sessions, queued):
    """last_sync_at comes back timezone-aware from PostgreSQL."""
    now = datetime.now(timezone.utc)
    with sessions() as db:
        team = _team(db)
        due = _connection(db, team, "due", last_sync_at=now - timedelta(hours=2))
        _connection(db, team, "fresh", last_sync_at=now - timedelta(minutes=5))
        never = _connection(db, team, "never")

    integration_tasks.run_scheduled_syncs()

    assert sorted(queued) == sorted([str(due.id), str(never.id)])


def test_sync_still_running_at_the_next_tick_is_not_queued_twice(sessions, queued):
    with sessions() as db:
        connection = _connection(db, _team(db), "slow")

    integration_tasks.run_scheduled_syncs()
    integration_tasks.run_scheduled_syncs()

    assert queued == [str(connection.id)]
    with sessions() as db:
        assert db.query(IntegrationSyncRun).count() == 1


def test_abandoned_running_sync_does_not_block_syncs_forever(sessions, queued):
    """A worker that died mid-sync leaves its run RUNNING."""
    with sessions() as db:
        connection = _connection(db, _team(db), "crashed")
        db.add(
            IntegrationSyncRun(
                connection_id=connection.id,
                started_at=datetime.now(timezone.utc) - timedelta(hours=3),
                status=SyncStatus.RUNNING,
                triggered_by="scheduled",
            )
        )
        db.commit()

    integration_tasks.run_scheduled_syncs()

    assert queued == [str(connection.id)]


def test_failed_enqueue_is_recorded_and_does_not_stop_the_others(sessions, monkeypatch):
    with sessions() as db:
        team = _team(db)
        ids = {str(_connection(db, team, name).id) for name in ("one", "two")}
    tried = []

    def broker_down(connection_id, run_id):
        tried.append(connection_id)
        raise ConnectionError("broker down")

    monkeypatch.setattr(integration_tasks.run_integration_sync, "delay", broker_down)

    integration_tasks.run_scheduled_syncs()

    assert set(tried) == ids
    with sessions() as db:
        assert [run.status for run in db.query(IntegrationSyncRun)] == [SyncStatus.FAILED] * 2


def test_deleted_connection_is_not_synced(sessions, queued):
    with sessions() as db:
        _connection(db, _team(db), "gone", deleted_at=datetime.now(timezone.utc))

    integration_tasks.run_scheduled_syncs()

    assert queued == []


def test_a_retried_bound_task_takes_the_lock_again(sessions):
    from app.celery_app import celery_app

    attempts = []

    @celery_app.task(bind=True, max_retries=2, default_retry_delay=0, name="test.single_run_retry")
    @single_run("test.retry")
    def flaky(self):
        attempts.append(self.request.retries)
        if len(attempts) < 2:
            raise self.retry(exc=ValueError("try again"))
        return "done"

    try:
        assert flaky.apply().get() == "done"
    finally:
        celery_app.tasks.pop("test.single_run_retry")
    assert attempts == [0, 1]


def test_job_still_runs_when_the_lock_query_fails(monkeypatch):
    from sqlalchemy import create_engine

    unreachable = create_engine("postgresql+psycopg2://nobody@127.0.0.1:1/none", connect_args={"connect_timeout": 2})
    monkeypatch.setattr(single_run_module, "engine", unreachable)

    @single_run("test.no_lock")
    def job():
        return "done"

    assert job() == "done"
