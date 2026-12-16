"""Celery tasks for Slack and email notifications."""

import asyncio
import hashlib
import logging
from datetime import date
from typing import Awaitable, Callable, Optional
from uuid import UUID

from redis.exceptions import RedisError
from sqlalchemy.orm import Session

from app.celery_app import celery_app
from app.core.cache import get_redis
from app.core.db import SessionLocal
from app.core.single_run import single_run
from app.services.anomaly import AnomalyDetectionService
from app.services.slack_notifications import (
    check_and_send_burn_rate_alert,
    check_and_send_idle_spend_alert,
    send_daily_summary_report,
    send_weekly_report_report,
    check_and_send_anomaly_alert,
)
from app.models.alert_settings import AlertSettings

logger = logging.getLogger(__name__)

ALERT_SENT_TTL_SECONDS = 2 * 24 * 3600


def _today() -> str:
    return date.today().isoformat()


def _team_ids_with_alerts_enabled(db) -> list[UUID]:
    """Teams with Slack or email alerts enabled."""
    slack_teams = {
        r.team_id
        for r in db.query(AlertSettings)
        .filter(
            AlertSettings.enable_slack.is_(True),
            AlertSettings.slack_webhook_encrypted.isnot(None),
        )
        .all()
    }
    email_teams = {
        r.team_id
        for r in db.query(AlertSettings)
        .filter(
            AlertSettings.enable_email.is_(True),
            AlertSettings.email_recipients.isnot(None),
            AlertSettings.email_recipients != "",
        )
        .all()
    }
    return list(slack_teams | email_teams)


def _daily(db: Session, team_id: UUID) -> str:
    return _today()


def _daily_per_anomalies(db: Session, team_id: UUID) -> str:
    """Changes when an anomaly appears or gets more severe, so a new one is not held back until tomorrow."""
    anomalies = AnomalyDetectionService(db).detect(team_id=team_id).anomalies
    found = sorted(str([a.get(k) for k in ("type", "date", "provider", "gpu_type", "severity")]) for a in anomalies)
    return f"{_today()}:{hashlib.sha256(repr(found).encode()).hexdigest()[:16]}"


def _already_sent(key: str) -> bool:
    try:
        client = get_redis()
        return client is not None and client.exists(key) > 0
    except RedisError as e:
        logger.warning(f"Could not check whether an alert was already sent, sending it: {e}")
        return False


def _mark_sent(key: str) -> None:
    try:
        client = get_redis()
        if client is not None:
            client.set(key, "1", ex=ALERT_SENT_TTL_SECONDS)
    except RedisError as e:
        logger.warning(f"Could not record that an alert was sent, it may repeat: {e}")


def _run_for_teams(
    task,
    what: str,
    send: Callable[[Session, UUID], Awaitable[bool]],
    team_ids: Optional[list[str]] = None,
    once_per: Optional[Callable[[Session, UUID], str]] = None,
    **task_kwargs,
) -> bool:
    """
    Run `send` for each team with alerts enabled; True if anything was sent.

    One team's failure does not hold up the others, and only the failed teams are retried, so
    nobody gets the same report twice. Each call gets its own event loop: other tasks in the same
    worker use asyncio.run() too, which leaves no current loop to pick up.

    The alert checks run several times a day on the same daily data. `once_per` names what an alert
    is about; a team already alerted about it (by Slack or email) is skipped. Without Redis the
    alert is sent anyway.
    """
    if team_ids:
        teams = [UUID(t) for t in team_ids]
    else:
        with SessionLocal() as db:
            teams = _team_ids_with_alerts_enabled(db)

    sent, failed, error = False, [], None
    for team_id in teams:
        try:
            with SessionLocal() as db:
                key = f"heliox:alert-sent:{task.name}:{team_id}:{once_per(db, team_id)}" if once_per else None
                if key and _already_sent(key):
                    continue
                if asyncio.run(send(db, team_id)):
                    sent = True
                    if key:
                        _mark_sent(key)
        except Exception as e:
            logger.error(f"{what} failed for team {team_id}: {e}", exc_info=True)
            failed.append(str(team_id))
            error = e

    if failed:
        raise task.retry(exc=error, args=(), kwargs={**task_kwargs, "team_ids": failed})
    logger.info(f"{what}: {'sent' if sent else 'nothing to send'} ({len(teams)} team(s))")
    return sent


@celery_app.task(
    name="app.tasks.slack_tasks.check_burn_rate_task",
    bind=True,
    max_retries=3,
    default_retry_delay=300,  # 5 minutes
)
@single_run("check_burn_rate_task")
def check_burn_rate_task(self, date_str: Optional[str] = None, team_ids: Optional[list[str]] = None):
    """Alert teams whose burn rate passed their threshold on `date_str` (YYYY-MM-DD, default yesterday)."""

    def send(db: Session, team_id: UUID):
        return check_and_send_burn_rate_alert(db, team_id, date_str)

    def day(db: Session, team_id: UUID) -> str:
        return date_str or _today()

    sent = _run_for_teams(self, "Burn rate check", send, team_ids, once_per=day, date_str=date_str)
    return {"alert_sent": sent, "date": date_str}


@celery_app.task(
    name="app.tasks.slack_tasks.check_idle_spend_task",
    bind=True,
    max_retries=3,
    default_retry_delay=300,  # 5 minutes
)
@single_run("check_idle_spend_task")
def check_idle_spend_task(self, team_ids: Optional[list[str]] = None):
    """Alert teams with high-severity idle spend."""
    return {"alert_sent": _run_for_teams(self, "Idle spend check", check_and_send_idle_spend_alert, team_ids, _daily)}


@celery_app.task(
    name="app.tasks.slack_tasks.send_daily_summary_task",
    bind=True,
    max_retries=3,
    default_retry_delay=600,  # 10 minutes
)
@single_run("send_daily_summary_task")
def send_daily_summary_task(self, team_ids: Optional[list[str]] = None):
    """Send the daily summary to each team with alerts enabled."""
    return {"sent": _run_for_teams(self, "Daily summary", send_daily_summary_report, team_ids)}


@celery_app.task(
    name="app.tasks.slack_tasks.check_anomalies_task",
    bind=True,
    max_retries=3,
    default_retry_delay=300,
)
@single_run("check_anomalies_task")
def check_anomalies_task(self, team_ids: Optional[list[str]] = None):
    """Alert teams about detected anomalies."""
    return {
        "alert_sent": _run_for_teams(
            self, "Anomaly check", check_and_send_anomaly_alert, team_ids, _daily_per_anomalies
        )
    }


@celery_app.task(
    name="app.tasks.slack_tasks.send_weekly_report_task",
    bind=True,
    max_retries=3,
    default_retry_delay=600,
)
@single_run("send_weekly_report_task")
def send_weekly_report_task(self, team_ids: Optional[list[str]] = None):
    """Send the weekly report to each team with alerts enabled."""
    return {"sent": _run_for_teams(self, "Weekly report", send_weekly_report_report, team_ids)}
