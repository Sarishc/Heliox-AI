"""
Record when each team first reached an activation step (HLX-078).

Steps are recorded where the data is saved, so every way in counts: the web app, the API, the agent,
cloud syncs and CSV uploads. Saving a team, an API key, a cost or usage row, a budget, or alert
settings with a channel switched on records its step through a flush hook. Two writes bypass the ORM
(bulk ingestion) and the dashboard view is a read, so those call ``record`` themselves.

A step's time is written only while it is empty, so it is the first time and later events never move
it. It is part of the caller's transaction: a rolled back save records nothing.
"""

from __future__ import annotations

import logging
import statistics
from collections import Counter
from collections.abc import Collection
from contextlib import nullcontext
from datetime import datetime, timezone
from itertools import takewhile
from uuid import UUID

from sqlalchemy import Insert, event, insert, update
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from app.models.alert_settings import AlertSettings
from app.models.budget import BudgetPolicy
from app.models.cost import CostSnapshot, UsageSnapshot
from app.models.team import Team
from app.models.team_activation import STEPS, TeamActivation
from app.models.team_api_key import TeamAPIKey

logger = logging.getLogger(__name__)

# Steps already recorded and committed, per process. Saves a statement on every later save of the
# same kind; a team whose step is known only to another process just runs one harmless UPDATE.
_known: set[tuple[UUID, str]] = set()
_PENDING = "heliox_activation_pending"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_row(conn, team_id: UUID) -> None:
    name = conn.dialect.name
    stmt: Insert
    if name == "postgresql":
        stmt = postgresql.insert(TeamActivation).values(team_id=team_id).on_conflict_do_nothing()
    elif name == "sqlite":
        stmt = sqlite.insert(TeamActivation).values(team_id=team_id).on_conflict_do_nothing()
    else:  # pragma: no cover - only PostgreSQL and SQLite are supported
        if conn.execute(TeamActivation.__table__.select().where(TeamActivation.team_id == team_id)).first():
            return
        stmt = insert(TeamActivation).values(team_id=team_id)
    conn.execute(stmt)


def _guarded(conn):
    """A savepoint on PostgreSQL, so a failed write can't poison the caller's transaction.

    SQLite (tests only) takes none: its Python driver handles savepoints badly, and a failed
    statement there doesn't abort the transaction anyway.
    """
    return conn.begin_nested() if conn.dialect.name == "postgresql" else nullcontext()


def _write(conn, team_id: UUID, step: str, at: datetime) -> None:
    column = getattr(TeamActivation, STEPS[step])
    _ensure_row(conn, team_id)
    conn.execute(
        update(TeamActivation).where(TeamActivation.team_id == team_id, column.is_(None)).values({STEPS[step]: at})
    )


def _seen(session: Session, key: tuple[UUID, str]) -> bool:
    """Recorded already: committed earlier in this process, or written earlier in this transaction."""
    return key in _known or key in session.info.get(_PENDING, ())


def record(db: Session, team_id: UUID | str | None, step: str) -> bool:
    """Record ``step`` for the team if it has not happened before. Never raises.

    Returns whether it wrote anything, so a read-only caller knows whether to commit.
    """
    if team_id is None:
        return False
    team_id = UUID(str(team_id))
    if _seen(db, (team_id, step)):
        return False
    try:
        conn = db.connection()
        with _guarded(conn):
            _write(conn, team_id, step, _now())
        db.info.setdefault(_PENDING, set()).add((team_id, step))
        return True
    except Exception:  # an activation time must never break the request that triggered it
        logger.warning("Could not record activation step %s for team %s", step, team_id, exc_info=True)
        return False


def _alert_configured(settings: AlertSettings) -> bool:
    slack = bool(settings.enable_slack and settings.slack_webhook_encrypted)
    email = bool(settings.enable_email and (settings.email_recipients or "").strip())
    return slack or email


def _steps_in_flush(session: Session) -> set[tuple[UUID, str]]:
    found: set[tuple[UUID, str]] = set()
    for obj in session.new:
        if isinstance(obj, Team):
            found.add((obj.id, "signed_up"))
        elif isinstance(obj, TeamAPIKey):
            found.add((obj.team_id, "first_api_key"))
        elif isinstance(obj, (CostSnapshot, UsageSnapshot)) and not obj.is_sample:
            found.add((obj.team_id, "first_data"))
        elif isinstance(obj, BudgetPolicy):
            found.add((obj.team_id, "first_alert"))
    for obj in list(session.new) + list(session.dirty):
        if isinstance(obj, AlertSettings) and _alert_configured(obj):
            found.add((obj.team_id, "first_alert"))
    keys = {(UUID(str(t)), s) for t, s in found if t is not None}
    return {k for k in keys if not _seen(session, k)}


@event.listens_for(Session, "after_flush")
def _record_saved_steps(session: Session, flush_context) -> None:
    steps = _steps_in_flush(session)
    if not steps:
        return
    at = _now()
    conn = session.connection()
    for team_id, step in sorted(steps, key=lambda s: (str(s[0]), s[1])):
        try:
            with _guarded(conn):
                _write(conn, team_id, step, at)
        except Exception:
            logger.warning("Could not record activation step %s for team %s", step, team_id, exc_info=True)
            continue
        session.info.setdefault(_PENDING, set()).add((team_id, step))


@event.listens_for(Session, "after_commit")
def _remember_committed(session: Session) -> None:
    _known.update(session.info.pop(_PENDING, set()))


@event.listens_for(Session, "after_rollback")
def _forget_rolled_back(session: Session) -> None:
    # Also fires when a savepoint (begin_nested) rolls back, so a step written inside it is retried
    session.info.pop(_PENDING, None)


def forget_cache() -> None:
    """For tests: drop what this process remembers."""
    _known.clear()


def summary(db: Session, exclude_team_ids: Collection[UUID] = frozenset(), since: datetime | None = None) -> dict:
    """How many teams reached each step, the median hours from sign-up to it, and where teams stopped.

    A team stopped just before the first step of STEPS that it hasn't reached: "stopped at first_api_key"
    is a team with a key that never sent data, even if it looked at the empty dashboard.
    ``since`` keeps only teams that signed up from then on.
    """
    query = db.query(TeamActivation)
    if since is not None:
        query = query.filter(TeamActivation.signed_up_at >= since)
    rows = [r for r in query.all() if r.team_id not in exclude_team_ids]
    signed = [r for r in rows if r.signed_up_at is not None]
    stopped: Counter[str] = Counter()
    for r in signed:
        reached = list(takewhile(lambda step: getattr(r, STEPS[step]) is not None, STEPS))
        stopped[reached[-1]] += 1  # never empty: these teams signed up
    steps = []
    for step, column in STEPS.items():
        if step == "signed_up":
            continue
        hours = [
            (getattr(r, column) - r.signed_up_at).total_seconds() / 3600
            for r in signed
            if getattr(r, column) is not None
        ]
        steps.append(
            {
                "step": step,
                "teams_reached": len(hours),
                "teams_stopped_here": stopped[step],
                "share_of_teams": round(len(hours) / len(signed), 4) if signed else None,
                "median_hours_after_signup": round(statistics.median(hours), 2) if hours else None,
            }
        )
    return {"teams_signed_up": len(signed), "teams_stopped_after_signup": stopped["signed_up"], "steps": steps}
