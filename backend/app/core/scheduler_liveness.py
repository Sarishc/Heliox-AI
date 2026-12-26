"""Tell whether Celery Beat, the scheduler, is alive.

Beat publishes a job at least every five minutes (integration-syncs). Each publish leaves a mark in Redis
that expires, so a missing mark means that scheduled syncs, alerts and reports have stopped. The mark comes
from Beat itself, not from a worker: a stopped worker and a stopped scheduler are told apart.
"""

import logging

from celery import signals

from app.core.cache import get_redis

logger = logging.getLogger(__name__)

KEY = "heliox:scheduler:alive"
SILENT_AFTER_SECONDS = 15 * 60  # three missed publishes

_in_beat = False  # other processes publish jobs too, which says nothing about Beat


def _mark_alive() -> None:
    try:
        client = get_redis()
        if client is not None:
            client.set(KEY, "1", ex=SILENT_AFTER_SECONDS)
    except Exception:  # the mark must never stop Beat from publishing
        logger.warning("Could not record that the scheduler is alive", exc_info=True)


@signals.beat_init.connect
@signals.beat_embedded_init.connect
def _beat_started(**kwargs) -> None:
    global _in_beat
    _in_beat = True
    _mark_alive()


@signals.after_task_publish.connect
def _job_published(**kwargs) -> None:
    if _in_beat:
        _mark_alive()


def scheduler_is_alive(client) -> bool:
    return bool(client.exists(KEY))
