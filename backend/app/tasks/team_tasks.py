"""Daily care for teams: erase deleted ones (HLX-108), remind of expiring API keys (HLX-109)."""

import asyncio

from app.celery_app import celery_app
from app.core.db import SessionLocal
from app.core.single_run import single_run
from app.services.api_keys import remind_of_expiring_keys
from app.services.team_data import erase_expired_teams


# A team can have millions of rows, so this may take longer than the other jobs
@celery_app.task(name="app.tasks.team_tasks.erase_deleted_teams", time_limit=3600, soft_time_limit=3500)
@single_run("erase_deleted_teams")
def erase_deleted_teams() -> int:
    with SessionLocal() as db:
        return erase_expired_teams(db)


@celery_app.task(name="app.tasks.team_tasks.remind_of_expiring_api_keys")
@single_run("remind_of_expiring_api_keys")
def remind_of_expiring_api_keys() -> int:
    with SessionLocal() as db:
        return asyncio.run(remind_of_expiring_keys(db))
