"""HLX-104: every job in the Beat schedule is single-run, or listed here with the reason it need not be."""

from app.celery_app import celery_app

EXEMPT = {
    "app.tasks.integration_tasks.check_stale_integrations_task": "holds its own Redis lock while it runs (HLX-079)",
    "app.tasks.usage_tasks.export_stripe_metering": "billing; keeps its own per-day export record and is left unchanged",
    "app.tasks.usage_tasks.cleanup_old_usage_events": "deletes by age, so repeating it changes nothing",
    "app.tasks.usage_tasks.cleanup_old_daily_rollups": "deletes by age, so repeating it changes nothing",
}


def test_every_scheduled_job_is_single_run_or_exempt():
    scheduled = {entry["task"] for entry in celery_app.conf.beat_schedule.values()}
    locked = {name for name in scheduled if getattr(celery_app.tasks[name].run, "single_run", False)}

    assert scheduled - locked == set(EXEMPT)
