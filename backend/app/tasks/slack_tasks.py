"""Celery tasks for Slack and email notifications."""

import asyncio
import logging
from typing import Awaitable, Callable, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.celery_app import celery_app
from app.core.db import SessionLocal
from app.services.slack_notifications import (
    check_and_send_burn_rate_alert,
    check_and_send_idle_spend_alert,
    send_daily_summary_report,
    send_weekly_report_report,
    check_and_send_anomaly_alert,
)
from app.models.alert_settings import AlertSettings

logger = logging.getLogger(__name__)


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


def _run_for_teams(
    task,
    what: str,
    send: Callable[[Session, UUID], Awaitable[bool]],
    team_ids: Optional[list[str]] = None,
    **task_kwargs,
) -> bool:
    """
    Run `send` for each team with alerts enabled; True if anything was sent.

    One team's failure does not hold up the others, and only the failed teams are retried, so
    nobody gets the same report twice. Each call gets its own event loop: other tasks in the same
    worker use asyncio.run() too, which leaves no current loop to pick up.
    """
    db = SessionLocal()
    try:
        teams = [UUID(t) for t in team_ids] if team_ids else _team_ids_with_alerts_enabled(db)
        sent, failed, error = False, [], None
        for team_id in teams:
            try:
                sent = asyncio.run(send(db, team_id)) or sent
            except Exception as e:
                logger.error(f"{what} failed for team {team_id}: {e}", exc_info=True)
                db.rollback()
                failed.append(str(team_id))
                error = e
    finally:
        db.close()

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
def check_burn_rate_task(self, date_str: Optional[str] = None, team_ids: Optional[list[str]] = None):
    """Alert teams whose burn rate passed their threshold on `date_str` (YYYY-MM-DD, default yesterday)."""

    def send(db: Session, team_id: UUID):
        return check_and_send_burn_rate_alert(db, team_id, date_str)

    sent = _run_for_teams(self, "Burn rate check", send, team_ids, date_str=date_str)
    return {"alert_sent": sent, "date": date_str}


@celery_app.task(
    name="app.tasks.slack_tasks.check_idle_spend_task",
    bind=True,
    max_retries=3,
    default_retry_delay=300,  # 5 minutes
)
def check_idle_spend_task(self, team_ids: Optional[list[str]] = None):
    """Alert teams with high-severity idle spend."""
    return {"alert_sent": _run_for_teams(self, "Idle spend check", check_and_send_idle_spend_alert, team_ids)}


@celery_app.task(
    name="app.tasks.slack_tasks.send_daily_summary_task",
    bind=True,
    max_retries=3,
    default_retry_delay=600,  # 10 minutes
)
def send_daily_summary_task(self, team_ids: Optional[list[str]] = None):
    """Send the daily summary to each team with alerts enabled."""
    return {"sent": _run_for_teams(self, "Daily summary", send_daily_summary_report, team_ids)}


@celery_app.task(
    name="app.tasks.slack_tasks.check_anomalies_task",
    bind=True,
    max_retries=3,
    default_retry_delay=300,
)
def check_anomalies_task(self, team_ids: Optional[list[str]] = None):
    """Alert teams about detected anomalies."""
    return {"alert_sent": _run_for_teams(self, "Anomaly check", check_and_send_anomaly_alert, team_ids)}


@celery_app.task(
    name="app.tasks.slack_tasks.send_weekly_report_task",
    bind=True,
    max_retries=3,
    default_retry_delay=600,
)
def send_weekly_report_task(self, team_ids: Optional[list[str]] = None):
    """Send the weekly report to each team with alerts enabled."""
    return {"sent": _run_for_teams(self, "Weekly report", send_weekly_report_report, team_ids)}
