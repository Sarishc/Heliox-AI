"""Once a day: tell teams about prepaid GPUs that go unused, or that end soon."""

import asyncio
import logging
from datetime import datetime, timezone

from app.celery_app import celery_app
from app.core.db import SessionLocal
from app.core.single_run import single_run
from app.models.gpu_reservation import GpuReservation
from app.services.reservations import warnings
from app.services.slack_notifications import send_team_notice

logger = logging.getLogger(__name__)


@celery_app.task(name="app.tasks.reservation_tasks.check_reservations")
@single_run("check_reservations")
def check_reservations() -> dict:
    with SessionLocal() as db:
        teams = {t for (t,) in db.query(GpuReservation.team_id).filter(GpuReservation.is_sample.is_(False))}
    told = failed = 0
    for team_id in teams:
        try:
            with SessionLocal() as db:
                found = warnings(db, team_id)
                if not found:
                    continue
                sent = asyncio.run(
                    send_team_notice(
                        db,
                        team_id,
                        title="Your prepaid GPUs need a look",
                        lines=[text for _, _, text in found],
                        path="/reservations",
                        note="Heliox repeats this once a week while it lasts.",
                    )
                )
                if not sent:
                    continue  # tried again tomorrow
                for reservation, kind, _ in found:
                    if kind == "unused":
                        reservation.unused_alerted_at = datetime.now(timezone.utc)
                    else:
                        reservation.ending_alerted_for = reservation.ends_on
                db.commit()
                told += 1
        except Exception:  # one team's trouble must not keep the others waiting
            failed += 1
            logger.exception("Reservation check failed for team %s", team_id)
    return {"teams": len(teams), "told": told, "failed": failed}
