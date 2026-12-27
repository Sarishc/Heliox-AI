"""Every few minutes: find idle GPU workloads and ask whether to stop them."""

import asyncio
import logging

from app.celery_app import celery_app
from app.core.db import SessionLocal
from app.core.single_run import single_run
from app.models.auto_stop import OPEN, AutoStopSettings, StopRequest
from app.services import auto_stop
from app.services.slack_notifications import send_stop_requests

logger = logging.getLogger(__name__)


@celery_app.task(name="app.tasks.auto_stop_tasks.auto_stop_tick")
@single_run("auto_stop_tick")
def auto_stop_tick() -> dict:
    with SessionLocal() as db:
        teams = {t for (t,) in db.query(AutoStopSettings.team_id).filter(AutoStopSettings.enabled.is_(True))}
        teams |= {
            t for (t,) in db.query(StopRequest.team_id).filter(StopRequest.status.in_(OPEN), ~StopRequest.is_sample)
        }
    asked = failed = 0
    for team_id in teams:
        try:
            with SessionLocal() as db:
                asked += len(auto_stop.tick(db, team_id))
                db.commit()
                unsent = (
                    db.query(StopRequest)
                    .filter(
                        StopRequest.team_id == team_id,
                        StopRequest.status == "pending",
                        StopRequest.notified_at.is_(None),
                        StopRequest.is_sample.is_(False),
                    )
                    .all()
                )
                told: bool = asyncio.run(send_stop_requests(db, team_id, unsent)) if unsent else False
                if told:
                    for request in unsent:
                        request.notified_at = auto_stop.utcnow()
                    db.commit()
        except Exception:  # one team's trouble must not keep the others waiting
            failed += 1
            logger.exception("Auto-stop check failed for team %s", team_id)
    return {"teams": len(teams), "asked": asked, "failed": failed}
