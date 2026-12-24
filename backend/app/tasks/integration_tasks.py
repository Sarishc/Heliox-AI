"""Celery tasks for integration syncs."""

import logging
from datetime import date, datetime, timedelta, timezone
from functools import partial
from uuid import UUID


from celery.exceptions import Reject
from sqlalchemy import func, null, or_
from sqlalchemy.orm import Session

from app.celery_app import celery_app
from app.core.db import get_db
from app.core.single_run import single_run, try_lock
from app.integrations.base import IntegrationProvider, IntegrationStatus, IntegrationSyncError, SyncStatus
from app.integrations.daily_costs import SyncProgress, imported_until
from app.integrations.encryption import get_encryption
from app.integrations.models import IntegrationConnection, IntegrationSyncRun
from app.integrations.registry import integration_registry
from app.integrations.transient import is_transient

logger = logging.getLogger(__name__)

# A run is RUNNING from the moment it is queued, so this covers the wait for a worker as well as the
# sync itself (at most 5 minutes) and its retries. Older runs were abandoned: the next tick closes them.
SYNC_RUN_STALE_AFTER = timedelta(hours=2)

# Seconds before each further try when the provider or the network was busy. Not for AWS, which charges for
# every Cost Explorer request: there the next scheduled sync is the next try.
RETRY_AFTER = (60, 300, 900)


class SyncOvertaken(IntegrationSyncError):
    """Another sync of the connection saved first. Nothing is wrong with the connection."""


def _imported_until(metrics: dict) -> datetime:
    return imported_until(date.fromisoformat(metrics["date_range"]["end"]))


def _remembered(db: Session, connection_id: UUID) -> dict | None:
    """What the connection's latest sync added for the latest days, so that this one can correct it."""
    recent = IntegrationSyncRun.metrics_json["recent"]
    latest = (
        db.query(IntegrationSyncRun.metrics_json)
        .filter(IntegrationSyncRun.connection_id == connection_id, recent["from"].as_string().isnot(None))
        .order_by(IntegrationSyncRun.finished_at.desc())
        .first()
    )
    return latest[0]["recent"] if latest else None


def _save_progress(
    db: Session, metrics: dict, *, connection_id: UUID, sync_run_id: UUID, started_from: datetime | None
) -> None:
    """Runs in the transaction that saves the costs, and cancels it if another sync got there first."""
    db.query(IntegrationSyncRun).filter(IntegrationSyncRun.id == sync_run_id).update(
        {"metrics_json": metrics, "finished_at": datetime.now(timezone.utc)}
    )
    moved = (
        db.query(IntegrationConnection)
        .filter(
            IntegrationConnection.id == connection_id,
            IntegrationConnection.last_successful_sync_at.is_not_distinct_from(started_from),
        )
        .update({"last_successful_sync_at": _imported_until(metrics)}, synchronize_session=False)
    )
    if not moved:
        raise SyncOvertaken("Another sync of this connection finished meanwhile", operation="sync")


def _close_run(db: Session, sync_run: IntegrationSyncRun, error: str) -> None:
    sync_run.status = SyncStatus.FAILED
    sync_run.error = error
    sync_run.finished_at = datetime.now(timezone.utc)
    db.commit()


def queue_sync(db: Session, connection: IntegrationConnection, triggered_by: str) -> IntegrationSyncRun:
    """
    Record a sync and hand it to a worker. The run comes back FAILED if it could not be queued.

    It replaces a sync that waits to start or to be tried again, so that asking again doesn't pile them up.
    """
    now = datetime.now(timezone.utc)
    db.query(IntegrationSyncRun).filter(
        IntegrationSyncRun.connection_id == connection.id,
        IntegrationSyncRun.pipeline == "legacy",
        IntegrationSyncRun.status == SyncStatus.RUNNING,
        or_(IntegrationSyncRun.fetch_started_at.is_(None), IntegrationSyncRun.error.isnot(None)),
    ).update(
        {"status": SyncStatus.FAILED, "error": "Replaced by a newer sync", "finished_at": now},
        synchronize_session=False,
    )
    sync_run = IntegrationSyncRun(
        connection_id=connection.id, started_at=now, status=SyncStatus.RUNNING, triggered_by=triggered_by
    )
    db.add(sync_run)
    db.commit()
    db.refresh(sync_run)
    try:
        run_integration_sync.delay(str(connection.id), str(sync_run.id))
    except Exception:
        # Nothing was queued: close the run, or it would hold up this connection's next sync
        logger.error(f"Could not queue sync for connection {connection.id}", exc_info=True)
        _close_run(db, sync_run, "The sync could not be queued")
    return sync_run


# acks_late: a sync whose worker died goes to another worker. Running it again is safe, because the costs
# and how far they go are saved together. The attempts are counted, so one that kills its worker ends.
@celery_app.task(bind=True, max_retries=len(RETRY_AFTER), acks_late=True, reject_on_worker_lost=True)
def run_integration_sync(self, connection_id: str, sync_run_id: str):
    """Run a sync in the background, and again a little later if the provider or the network was busy."""
    tries = self.request.retries
    error = _run_sync(connection_id, sync_run_id, tries=tries)
    if error is None:
        return
    logger.warning(f"Sync run {sync_run_id} will be tried again: {error}")
    try:
        raise self.retry(exc=error, countdown=RETRY_AFTER[tries])
    except Reject:  # the retry could not be queued
        db = next(get_db())
        try:
            sync_run = db.query(IntegrationSyncRun).filter(IntegrationSyncRun.id == UUID(sync_run_id)).first()
            if sync_run:
                _close_run(db, sync_run, str(error))
        finally:
            db.close()
        raise


def _run_sync(connection_id: str, sync_run_id: str, *, tries: int) -> Exception | None:
    """
    One try of a sync. Returns the error if it is worth another try; the run then stays open.

    Args:
        connection_id: Integration connection ID
        sync_run_id: Sync run ID to update
        tries: How often it was tried before
    """
    logger.info(f"Starting integration sync for connection {connection_id}, run {sync_run_id}")

    def worth_another_try(error: Exception) -> bool:
        return tries < len(RETRY_AFTER) and provider != IntegrationProvider.AWS and is_transient(error)

    provider = None
    # Two syncs of one connection at once would both import the same days
    lock, may_run = try_lock(f"integration-sync:{connection_id}")
    db = next(get_db())

    try:
        # Get connection and sync run
        connection = db.query(IntegrationConnection).filter(IntegrationConnection.id == UUID(connection_id)).first()

        if not connection:
            logger.error(f"Connection {connection_id} not found")
            return None

        sync_run = db.query(IntegrationSyncRun).filter(IntegrationSyncRun.id == UUID(sync_run_id)).first()

        if not sync_run:
            logger.error(f"Sync run {sync_run_id} not found")
            return None

        if sync_run.status != SyncStatus.RUNNING:
            logger.warning(f"Sync run {sync_run_id} already finished; not running it again")
            return None

        if not may_run:
            _close_run(db, sync_run, "Another sync of this connection was already running")
            return None

        if sync_run.attempt - tries >= sync_run.max_attempts:
            connection.status = IntegrationStatus.ERROR
            connection.last_error = "The sync stopped before it finished, several times in a row"
            connection.last_sync_at = datetime.now(timezone.utc)
            _close_run(db, sync_run, connection.last_error)
            return None

        # Start it only if no newer sync replaced it just now
        started = (
            db.query(IntegrationSyncRun)
            .filter(IntegrationSyncRun.id == sync_run.id, IntegrationSyncRun.status == SyncStatus.RUNNING)
            .update(
                {
                    "attempt": IntegrationSyncRun.attempt + 1,
                    "fetch_started_at": datetime.now(timezone.utc),
                    "error": None,
                    "error_details": null(),
                },
                synchronize_session=False,
            )
        )
        db.commit()
        if not started:
            return None

        # Get integration class
        provider = IntegrationProvider(connection.provider)
        integration_class = integration_registry.get(provider)

        if not integration_class:
            error_msg = f"Integration provider {provider.value} not available"
            logger.error(error_msg)
            _close_run(db, sync_run, error_msg)
            return None

        # Decrypt config and create integration instance
        encryption = get_encryption()
        decrypted_config = encryption.decrypt_config(connection.config_encrypted)
        integration = integration_class(decrypted_config)

        # Run sync (need to await async function)
        try:
            import asyncio

            progress = SyncProgress(
                last_successful_sync_at=connection.last_successful_sync_at,
                remembered=_remembered(db, connection.id),
                save=partial(
                    _save_progress,
                    connection_id=connection.id,
                    sync_run_id=sync_run.id,
                    started_from=connection.last_successful_sync_at,
                ),
            )
            metrics = asyncio.run(integration.sync(team_id=str(connection.team_id), progress=progress))

            # Update sync run
            sync_run.status = SyncStatus.SUCCESS
            sync_run.metrics_json = metrics
            sync_run.finished_at = datetime.now(timezone.utc)

            # Update connection
            connection.status = IntegrationStatus.ACTIVE
            connection.last_sync_at = datetime.now(timezone.utc)
            connection.last_successful_sync_at = _imported_until(metrics)
            connection.last_error = None
            db.commit()  # before the metering below, whose own failure rolls this session back

            # Record ingestion usage for billing
            records_saved = metrics.get("records_saved", 0) if metrics else 0
            if records_saved > 0:
                from app.utils.usage_metering import record_ingestion_event

                try:
                    record_ingestion_event(
                        team_id=connection.team_id,
                        line_items_count=records_saved,
                        source=provider.value,
                        db=db,
                    )
                    logger.debug(f"Recorded ingestion usage: {records_saved} line items from {provider.value}")
                except Exception as usage_error:
                    logger.error(f"Failed to record ingestion usage: {usage_error}")

            logger.info(f"Integration sync completed successfully for {connection_id}")

            # SSE: notify team that sync finished
            try:
                from app.core.events import EventType, HelioxEvent, publish_event_sync

                publish_event_sync(
                    str(connection.team_id),
                    HelioxEvent(
                        event_type=EventType.SYNC_COMPLETED,
                        team_id=str(connection.team_id),
                        payload={
                            "connection_id": connection_id,
                            "provider": provider.value,
                            "records_saved": (metrics.get("records_saved", 0) if metrics else 0),
                        },
                    ),
                )
            except Exception:
                pass

        except Exception as sync_error:
            logger.error(
                f"Integration sync failed for {connection_id}: {sync_error}",
                exc_info=True,
            )

            db.rollback()
            sync_run.error = str(sync_error)
            sync_run.error_details = {"error_type": type(sync_error).__name__}
            if worth_another_try(sync_error):
                db.commit()
                return sync_error

            # Update sync run
            sync_run.status = SyncStatus.FAILED
            sync_run.finished_at = datetime.now(timezone.utc)

            if isinstance(sync_error, SyncOvertaken):
                db.commit()
                return None

            # Update connection
            connection.status = IntegrationStatus.ERROR
            connection.last_error = str(sync_error)
            connection.last_sync_at = datetime.now(timezone.utc)

            # SSE: notify team of sync failure
            try:
                from app.core.events import EventType, HelioxEvent, publish_event_sync

                publish_event_sync(
                    str(connection.team_id),
                    HelioxEvent(
                        event_type=EventType.SYNC_FAILED,
                        team_id=str(connection.team_id),
                        payload={
                            "connection_id": connection_id,
                            "provider": provider.value,
                            "error": str(sync_error),
                        },
                    ),
                )
            except Exception:
                pass

        db.commit()

    except Exception as e:
        logger.error(f"Critical error in integration sync task: {e}", exc_info=True)
        if worth_another_try(e):  # the database went away
            return e
        # Try to update sync run if possible
        try:
            db.rollback()
            sync_run = db.query(IntegrationSyncRun).filter(IntegrationSyncRun.id == UUID(sync_run_id)).first()
            if sync_run:
                sync_run.status = SyncStatus.FAILED
                sync_run.error = f"Critical error: {str(e)}"
                sync_run.finished_at = datetime.now(timezone.utc)
                db.commit()
        except:
            pass

    finally:
        db.close()
        if lock is not None:
            lock.close()  # ends the transaction, which releases the lock
    return None


@celery_app.task
@single_run("run_scheduled_syncs")
def run_scheduled_syncs():
    """
    Run scheduled syncs for all enabled integrations.

    This task should be scheduled to run periodically (e.g., every 5 minutes)
    and will trigger syncs for connections that are due based on their sync_interval_minutes.
    """
    logger.info("Running scheduled integration syncs")

    db = next(get_db())

    try:
        # Find connections that need syncing
        now = datetime.now(timezone.utc)

        # Query for connections where:
        # - auto_sync_enabled = True
        # - status = ACTIVE or ERROR
        # - last_sync_at is None OR (now - last_sync_at) >= sync_interval_minutes

        connections = (
            db.query(IntegrationConnection)
            .filter(
                IntegrationConnection.auto_sync_enabled == True,
                # One failure must not end automatic syncs: a connection in error is tried again
                IntegrationConnection.status.in_([IntegrationStatus.ACTIVE, IntegrationStatus.ERROR]),
                IntegrationConnection.deleted_at.is_(None),
            )
            .all()
        )

        # Close the runs whose worker died for good. A sync saves its costs once, at its end, and sets finished_at
        # with them: one that has it did finish.
        abandoned = db.query(IntegrationSyncRun).filter(
            IntegrationSyncRun.pipeline == "legacy",
            IntegrationSyncRun.status == SyncStatus.RUNNING,
            IntegrationSyncRun.started_at <= now - SYNC_RUN_STALE_AFTER,
        )
        abandoned.filter(IntegrationSyncRun.finished_at.isnot(None)).update(
            {"status": SyncStatus.SUCCESS, "error": None}, synchronize_session=False
        )
        abandoned.filter(IntegrationSyncRun.finished_at.is_(None)).update(
            {
                "status": SyncStatus.FAILED,
                "error": func.coalesce(IntegrationSyncRun.error, "The sync never finished"),
                "finished_at": now,
            },
            synchronize_session=False,
        )
        db.commit()

        # last_sync_at moves only when a sync finishes, so a slow one still looks due at the next tick
        syncing = {
            connection_id
            for (connection_id,) in db.query(IntegrationSyncRun.connection_id).filter(
                IntegrationSyncRun.pipeline == "legacy",
                IntegrationSyncRun.status == SyncStatus.RUNNING,
                IntegrationSyncRun.started_at > now - SYNC_RUN_STALE_AFTER,
            )
        }

        synced_count = 0

        for connection in connections:
            if connection.id in syncing:
                continue

            # Check if sync is due
            if connection.last_sync_at is None:
                should_sync = True
            else:
                last_sync_at = connection.last_sync_at
                if last_sync_at.tzinfo is None:  # SQLite drops the zone; values are stored in UTC
                    last_sync_at = last_sync_at.replace(tzinfo=timezone.utc)
                minutes_since_sync = (now - last_sync_at).total_seconds() / 60
                should_sync = minutes_since_sync >= connection.sync_interval_minutes

            if should_sync:
                if queue_sync(db, connection, "scheduled").status == SyncStatus.FAILED:
                    continue
                synced_count += 1

                logger.info(f"Scheduled sync for connection {connection.id}")

        logger.info(f"Scheduled {synced_count} integration syncs")

    except Exception as e:
        logger.error(f"Error in scheduled syncs task: {e}", exc_info=True)

    finally:
        db.close()


@celery_app.task(bind=True, max_retries=2)
def check_stale_integrations_task(self):
    """HLX-079: alert once per stale episode when a source has not synced successfully for 36 h."""
    import asyncio

    from app.core.db import SessionLocal
    from app.services.integration_health import alert_stale_integrations

    from app.core.cache import get_redis

    # One run at a time: two overlapping runs could both alert before either records it
    redis_client = get_redis()
    lock_key = "heliox:lock:integration-stale-check"
    if redis_client is not None and not redis_client.set(lock_key, "1", nx=True, ex=600):
        logger.info("Stale-integration check already running; skipping this tick")
        return {"alerts_sent": 0, "skipped": True}

    db = SessionLocal()
    try:
        sent = asyncio.run(alert_stale_integrations(db))
        logger.info("Stale-integration check: %s alert(s) sent", sent)
        return {"alerts_sent": sent}
    except Exception as e:
        logger.error(f"Stale-integration check failed: {e}", exc_info=True)
        raise self.retry(exc=e, countdown=300)
    finally:
        db.close()
        if redis_client is not None:
            redis_client.delete(lock_key)
