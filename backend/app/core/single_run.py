"""Keep a scheduled job from overlapping itself, across workers and schedulers.

``single_run`` holds a PostgreSQL advisory lock for as long as the job runs. A second run of the
same job (with the same arguments) that starts meanwhile is skipped, so a slow tick or a second
scheduler cannot repeat its alerts or rows. The lock belongs to a transaction on its own
connection: PostgreSQL frees it when the job ends or its worker dies.

The lock connection sits idle in its transaction while the job runs. If the server sets
``idle_in_transaction_session_timeout`` below the job time limit, it drops the lock early; that is
logged when the job ends.

It prevents overlap only. A run that starts after the previous one finished runs normally.
"""

import functools
import logging
from typing import Any, Callable

from celery import Task
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.db import engine

logger = logging.getLogger(__name__)

SKIPPED = {"skipped": True, "reason": "already running"}


def _try_lock(key: str):
    """Return (connection holding the lock or None, whether this run may proceed)."""
    if engine.dialect.name != "postgresql":
        return None, True
    connection = None
    try:
        connection = engine.connect()
        locked = connection.execute(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended('heliox:job:' || :key, 0))"), {"key": key}
        ).scalar_one()
    except SQLAlchemyError:
        # Run rather than miss an alert: if the database is really down, the job fails and retries itself
        logger.warning("single_run: could not take the lock for %s, running without it", key, exc_info=True)
        if connection is not None:
            connection.invalidate()
            connection.close()
        return None, True
    if not locked:
        connection.close()
        return None, False
    return connection, True


def single_run(name: str) -> Callable:
    """Skip a run of the job while another run with the same arguments is in progress.

    Put it under ``@celery_app.task`` so retries take the lock again.
    """

    def decorate(func: Callable) -> Callable:
        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            job_args = [arg for arg in args if not isinstance(arg, Task)]  # bind=True passes the task itself
            key = f"{name}:{job_args!r}:{sorted(kwargs.items())!r}"
            connection, may_run = _try_lock(key)
            if not may_run:
                logger.warning("single_run: %s is already running, skipping this run", name)
                return dict(SKIPPED)
            try:
                return func(*args, **kwargs)
            finally:
                if connection is not None:
                    try:
                        connection.close()  # ends the transaction, which releases the lock
                    except SQLAlchemyError:
                        # The work is done; a dropped connection already released the lock
                        logger.warning("single_run: lock connection for %s was lost", name, exc_info=True)

        wrapper.single_run = True  # lets a test check that every scheduled job is covered
        return wrapper

    return decorate
