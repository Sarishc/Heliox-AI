"""Celery tasks for Slack and email notifications."""

import asyncio
import hashlib
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Coroutine, Optional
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
from app.models.team import Team

logger = logging.getLogger(__name__)

ALERT_SENT_TTL_SECONDS = 2 * 24 * 3600
MONTHLY_SENT_TTL_SECONDS = 40 * 24 * 3600  # a monthly report must not repeat on a re-run weeks later


def _today() -> str:
    return date.today().isoformat()


def _team_ids_with_alerts_enabled(db) -> list[UUID]:
    """Teams with Slack or email alerts enabled, but not on sample data: nobody is alerted about made-up spend."""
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
    sample_teams = {team_id for (team_id,) in db.query(Team.id).filter(Team.sample_data_loaded_at.isnot(None))}
    return list((slack_teams | email_teams) - sample_teams)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


WEEKLY_CATCH_UP = timedelta(hours=12)


def _this_weeks_slot(weekday: int, hour: int, now: datetime) -> datetime:
    monday = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    return monday + timedelta(days=weekday, hours=hour)


def _teams_for_weekly_report(db: Session, now: Optional[datetime]) -> list[UUID]:
    """
    Teams with alerts on and the weekly report switched on. With ``now``, only those whose chosen
    day and hour this week has come, within the last 12 hours, and who have not had it since: a
    run missed while the worker was down is caught up at the next hourly run.
    """
    enabled = set(_team_ids_with_alerts_enabled(db))
    rows = (
        db.query(
            AlertSettings.team_id,
            AlertSettings.weekly_report_weekday,
            AlertSettings.weekly_report_hour,
            AlertSettings.last_weekly_report_at,
        )
        .filter(AlertSettings.weekly_report_enabled.is_(True))
        .all()
    )
    due = []
    for team_id, weekday, hour, last in rows:
        if team_id not in enabled:
            continue
        if now is not None:
            # Last week's slot too: a Sunday-evening slot is caught up after midnight on Monday
            slots = [
                s
                for s in (
                    _this_weeks_slot(weekday, hour, now),
                    _this_weeks_slot(weekday, hour, now) - timedelta(days=7),
                )
                if s <= now < s + WEEKLY_CATCH_UP
            ]
            if not slots:
                continue
            if last is not None and _aware(last) >= slots[0]:
                continue
        due.append(team_id)
    return due


def _aware(at: datetime) -> datetime:
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


async def _send_weekly_report(db: Session, team_id: UUID) -> bool:
    """Send one team's weekly report and, once it went out, note when, so the next hourly run skips it."""
    sent = await send_weekly_report_report(db, team_id)
    if not sent:
        return False  # nothing went out (no channel answered, or no data yet): the next hourly run tries again
    try:
        db.query(AlertSettings).filter(AlertSettings.team_id == team_id).update(
            {AlertSettings.last_weekly_report_at: _utcnow()}, synchronize_session=False
        )
        db.commit()
    except Exception:
        db.rollback()
        logger.warning(
            "Could not note that team %s had its weekly report; it may be sent again", team_id, exc_info=True
        )
    return sent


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
        return client is not None and bool(client.exists(key))
    except RedisError as e:
        logger.warning(f"Could not check whether an alert was already sent, sending it: {e}")
        return False


def _mark_sent(key: str, ttl: int = ALERT_SENT_TTL_SECONDS) -> None:
    try:
        client = get_redis()
        if client is not None:
            client.set(key, "1", ex=ttl)
    except RedisError as e:
        logger.warning(f"Could not record that an alert was sent, it may repeat: {e}")


def _run_for_teams(
    task,
    what: str,
    send: Callable[[Session, UUID], Coroutine[Any, Any, bool]],
    team_ids: Optional[list[str]] = None,
    once_per: Optional[Callable[[Session, UUID], str]] = None,
    sent_ttl: int = ALERT_SENT_TTL_SECONDS,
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
                        _mark_sent(key, sent_ttl)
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
def send_weekly_report_task(self, team_ids: Optional[list[str]] = None, all_teams: bool = False):
    """
    Send the weekly report to the teams whose chosen day and hour (UTC) is now (HLX-094).

    Beat runs this every hour. Each team is picked once a week, from its own hour (or the next run
    after it, if that one was missed); a retry goes only to the teams that failed. ``all_teams`` (the admin trigger) sends to every team that has
    the report switched on, now, even one that already had this week's report.
    ``team_ids`` is how a retry names the teams that failed.
    """
    if not team_ids:
        with SessionLocal() as db:
            team_ids = [str(t) for t in _teams_for_weekly_report(db, None if all_teams else _utcnow())]
        if not team_ids:
            logger.info("Weekly report: no team has it scheduled for this hour")
            return {"sent": False}
    sent = _run_for_teams(self, "Weekly report", _send_weekly_report, team_ids, all_teams=all_teams)
    return {"sent": sent}


@celery_app.task(
    name="app.tasks.slack_tasks.send_monthly_value_report_task",
    bind=True,
    max_retries=3,
    default_retry_delay=600,
)
@single_run("send_monthly_value_report_task")
def send_monthly_value_report_task(self, team_ids: Optional[list[str]] = None, month: Optional[str] = None):
    """
    Email the monthly value report (HLX-090) to teams with email alerts on.

    Beat runs it on the 1st at 09:00 UTC for the month just ended. ``month`` (YYYY-MM) names another
    month; a team is reported once per month, and a retry goes only to the teams that failed.
    """
    from app.services.monthly_value_report import month_bounds, previous_month, send_monthly_value_report

    if month:
        first, _ = month_bounds(date.fromisoformat(f"{month}-01"))
    else:
        first, _ = previous_month(_utcnow().date())

    async def send(db: Session, team_id: UUID) -> bool:
        return await send_monthly_value_report(db, team_id, first)

    sent = _run_for_teams(
        self,
        "Monthly value report",
        send,
        team_ids,
        lambda db, team_id: first.strftime("%Y-%m"),
        sent_ttl=MONTHLY_SENT_TTL_SECONDS,
        month=first.strftime("%Y-%m"),
    )
    return {"sent": sent, "month": first.strftime("%Y-%m")}
