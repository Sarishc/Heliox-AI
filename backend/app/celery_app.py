"""Celery application for async tasks and scheduled jobs."""

from celery import Celery, signals
from celery.schedules import crontab

from app.core.cache import redis_tls_options
from app.core.config import get_settings


# Initialize Sentry when worker starts (must run before tasks are loaded)
@signals.worker_init.connect
def _init_sentry_on_worker(**kwargs):
    from app.core.observability import init_sentry_celery

    init_sentry_celery()


settings = get_settings()

# Create Celery app first (before importing tasks to avoid circular import)
celery_app = Celery("heliox", broker=settings.REDIS_URL, backend=settings.REDIS_URL)

# Celery configuration
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone=settings.TIMEZONE or "UTC",
    enable_utc=True,
    task_track_started=True,
    task_time_limit=300,  # 5 minutes max
    task_soft_time_limit=240,  # 4 minutes soft limit
    worker_prefetch_multiplier=1,
    worker_max_tasks_per_child=1000,
    beat_schedule_filename="celerybeat-schedule.db",  # Local; use /app/data in Docker
)

# rediss://: the broker and result backend verify the server certificate and
# hostname like every other Redis client here (see app.core.cache).
_redis_tls = redis_tls_options(settings.REDIS_URL)
if _redis_tls:
    celery_app.conf.update(broker_use_ssl=dict(_redis_tls), redis_backend_use_ssl=dict(_redis_tls))

# Celery Beat schedule
celery_app.conf.beat_schedule = {
    # Daily summary at 9 AM local time
    "daily-summary": {
        "task": "app.tasks.slack_tasks.send_daily_summary_task",
        "schedule": crontab(hour=settings.DAILY_SUMMARY_HOUR or 9, minute=0),
    },
    # Weekly report: checked every hour, sent to the teams that chose this day and hour (HLX-094)
    "weekly-report": {
        "task": "app.tasks.slack_tasks.send_weekly_report_task",
        "schedule": crontab(minute=0),
    },
    # Monthly value report for the month just ended (HLX-090)
    "monthly-value-report": {
        "task": "app.tasks.slack_tasks.send_monthly_value_report_task",
        "schedule": crontab(day_of_month=1, hour=9, minute=0),
    },
    # Check burn rate every hour (8 AM - 8 PM)
    "check-burn-rate": {
        "task": "app.tasks.slack_tasks.check_burn_rate_task",
        "schedule": crontab(hour="8-20", minute=0),
    },
    # Check idle spend twice daily (10 AM, 4 PM)
    "check-idle-spend": {
        "task": "app.tasks.slack_tasks.check_idle_spend_task",
        "schedule": crontab(hour="10,16", minute=0),
    },
    # Check anomalies every 6 hours
    "check-anomalies": {
        "task": "app.tasks.slack_tasks.check_anomalies_task",
        "schedule": crontab(hour="*/6", minute=15),
    },
    "budget-guardrails": {
        "task": "app.tasks.budget_tasks.budget_guardrails_tick",
        "schedule": crontab(hour="*", minute=5),
    },
    # Daily rollups at 1 AM
    "daily-rollups": {
        "task": "app.tasks.rollup_tasks.compute_daily_rollups",
        "schedule": crontab(hour=1, minute=0),
    },
    # Integration syncs every 5 minutes
    "integration-syncs": {
        "task": "app.tasks.integration_tasks.run_scheduled_syncs",
        "schedule": crontab(minute="*/5"),
    },
    # Ask about GPU workloads that sit idle, and end requests that no longer apply
    "auto-stop": {
        "task": "app.tasks.auto_stop_tasks.auto_stop_tick",
        "schedule": crontab(minute="*/5"),
    },
    # Prepaid GPUs that go unused, or that end soon
    "reservation-check": {
        "task": "app.tasks.reservation_tasks.check_reservations",
        "schedule": crontab(hour=9, minute=10),
    },
    # HLX-079: alert once when a data source has not synced successfully for 36 h
    "integration-stale-check": {
        "task": "app.tasks.integration_tasks.check_stale_integrations_task",
        "schedule": crontab(minute=20),
    },
    # Usage metering: Daily rollup at 02:00 UTC
    "usage-daily-rollup": {
        "task": "app.tasks.usage_tasks.rollup_daily_usage",
        "schedule": crontab(hour=2, minute=0),
    },
    # Usage metering: Daily seats snapshot at 03:00 UTC
    "usage-seats-snapshot": {
        "task": "app.tasks.usage_tasks.snapshot_daily_seats",
        "schedule": crontab(hour=3, minute=0),
    },
    # Stripe metering: Export usage to Stripe after rollups (03:30 UTC)
    "stripe-metering-export": {
        "task": "app.tasks.usage_tasks.export_stripe_metering",
        "schedule": crontab(hour=3, minute=30),
    },
    # Usage retention: Cleanup old events weekly (Sunday 04:00 UTC)
    "usage-cleanup-events": {
        "task": "app.tasks.usage_tasks.cleanup_old_usage_events",
        "schedule": crontab(hour=4, minute=0, day_of_week=0),
    },
    # Usage retention: Cleanup old rollups monthly (1st of month, 05:00 UTC)
    "usage-cleanup-rollups": {
        "task": "app.tasks.usage_tasks.cleanup_old_daily_rollups",
        "schedule": crontab(hour=5, minute=0, day_of_month=1),
    },
    # Demo environment: daily reset at 03:00 UTC (only runs when DEMO_MODE=True)
    "demo-daily-reset": {
        "task": "app.tasks.demo_tasks.reset_demo_environment",
        "schedule": crontab(hour=3, minute=0),
    },
    # Inference tracking: nightly rollup at 01:30 UTC (after attribution window)
    "inference-daily-rollup": {
        "task": "inference.daily_rollup",
        "schedule": crontab(hour=1, minute=30),
    },
    # HLX-108: erase teams deleted more than 30 days ago
    "erase-deleted-teams": {
        "task": "app.tasks.team_tasks.erase_deleted_teams",
        "schedule": crontab(hour=4, minute=30),
    },
    # HLX-109: a week before an API key expires
    "api-key-expiry-reminder": {
        "task": "app.tasks.team_tasks.remind_of_expiring_api_keys",
        "schedule": crontab(hour=9, minute=30),
    },
}

import app.core.scheduler_liveness  # noqa: E402,F401  (records that Beat is alive)

# Import task modules after celery_app exists (for Beat/worker autodiscovery)
import app.tasks.auto_stop_tasks  # noqa: F401
import app.tasks.reservation_tasks  # noqa: F401
import app.tasks.budget_tasks  # noqa: F401
import app.tasks.demo_tasks  # noqa: F401
import app.tasks.inference_tasks  # noqa: F401
import app.tasks.integration_tasks  # noqa: F401
import app.tasks.rollup_tasks  # noqa: F401
import app.tasks.slack_tasks  # noqa: F401
import app.tasks.team_tasks  # noqa: F401
import app.tasks.usage_tasks  # noqa: F401

# The shadow cost-ledger worker exists only when explicitly enabled, and is never in the Beat schedule
if settings.LEDGER_SHADOW_WORKER_ENABLED:
    import app.tasks.ledger_shadow_tasks  # noqa: F401
