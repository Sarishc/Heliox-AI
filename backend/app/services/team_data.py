"""A team's data as a whole: export all of it, delete the team, undo that, erase it for good (HLX-108).

Which tables belong to a team is read from the models, so a new table is exported and checked for
leftovers without being listed here.
"""

import json
import logging
import re
import shutil
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import IO, Iterator, Optional, cast
from uuid import UUID

from sqlalchemy import Table, delete, func, select, tuple_
from sqlalchemy.orm import Session
from sqlalchemy.sql import ColumnElement

from app.core.config import get_settings
from app.models.base import Base
from app.models.billing import SubscriptionStatus, TeamSubscription
from app.models.deleted_teams import INCLUDE_DELETED
from app.models.team import Team
from app.models.team_member import TeamMember, TeamRole
from app.models.user import User

logger = logging.getLogger(__name__)

RETENTION = timedelta(days=30)  # stated in docs/DATA_RETENTION.md and in the app

# Credentials and what could be used to guess them: useless to the team, harmful in a lost file
_SECRET = re.compile(r"(_encrypted|_hash|password|secret)$|(^|_)token$")

_LIVE = {
    SubscriptionStatus.ACTIVE,
    SubscriptionStatus.TRIALING,
    SubscriptionStatus.PAST_DUE,
    SubscriptionStatus.UNPAID,
    SubscriptionStatus.INCOMPLETE,
}


def erase_at(team: Team) -> datetime:
    deleted_at = team.deleted_at
    if deleted_at is None:
        raise ValueError(f"Team {team.id} is not deleted")
    if deleted_at.tzinfo is None:  # SQLite
        deleted_at = deleted_at.replace(tzinfo=timezone.utc)
    return deleted_at + RETENTION


def _belongs_to(table: Table, team_id: UUID) -> Optional[ColumnElement]:
    """The condition for the team's rows in this table, or None if it holds nothing of a team."""
    if table.name == "teams":
        return table.c.id == team_id
    if "team_id" in table.c:
        return table.c.team_id == team_id
    for constraint in sorted(table.foreign_key_constraints, key=lambda c: str(c.name or "")):
        if constraint.ondelete != "CASCADE":
            continue
        parent = _belongs_to(constraint.referred_table, team_id)
        if parent is not None:
            referred = [element.column for element in constraint.elements]
            return tuple_(*constraint.columns).in_(select(*referred).where(parent))
    return None


def team_tables(team_id: UUID) -> Iterator[tuple[Table, ColumnElement]]:
    import app.integrations.models  # noqa: F401  (registers its tables)
    import app.models  # noqa: F401

    for table in Base.metadata.sorted_tables:
        condition = _belongs_to(table, team_id)
        if condition is not None:
            yield table, condition


def _plain(value: object) -> str:
    return value.hex() if isinstance(value, bytes) else str(value)


def write_export(db: Session, team_id: UUID, target: IO[bytes]) -> dict[str, int]:
    """Write a zip with one JSON-lines file per table; returns the rows written per table."""
    counts: dict[str, int] = {}

    def add(archive: zipfile.ZipFile, name: str, statement) -> None:
        counts[name] = 0
        with archive.open(f"{name}.jsonl", "w", force_zip64=True) as entry:
            # A server-side cursor: a team can have millions of rows
            for row in db.execute(statement, execution_options={"yield_per": 1000}).mappings():
                entry.write(json.dumps(dict(row), default=_plain, ensure_ascii=False).encode() + b"\n")
                counts[name] += 1

    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for table, condition in team_tables(team_id):
            columns = [column for column in table.c if not _SECRET.search(column.name)]
            add(archive, table.name, select(*columns).where(condition))
        people = select(TeamMember.__table__.c.user_id).where(TeamMember.__table__.c.team_id == team_id)
        users = User.__table__.c
        add(archive, "users", select(users.id, users.email, users.full_name).where(users.id.in_(people)))
        about = {
            "team_id": str(team_id),
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "format": "One file per table, one JSON object per line. Passwords, keys and tokens are left out.",
            "rows": counts,
        }
        archive.writestr("export.json", json.dumps(about, indent=2))
    return counts


def has_live_subscription(db: Session, team_id: UUID) -> bool:
    """Whether Stripe would go on charging for the team."""
    subscription = db.query(TeamSubscription).filter(TeamSubscription.team_id == team_id).first()
    return bool(
        subscription
        and subscription.stripe_subscription_id
        and subscription.status in _LIVE
        and not subscription.cancel_at_period_end
    )


def deleted_teams_of(db: Session, user_id: UUID) -> list[Team]:
    """The deleted teams this person owned and can still restore."""
    return (
        db.query(Team)
        .execution_options(**INCLUDE_DELETED)
        .join(TeamMember, TeamMember.team_id == Team.id)
        .filter(TeamMember.user_id == user_id, TeamMember.role == TeamRole.OWNER, Team.deleted_at.isnot(None))
        .order_by(Team.deleted_at.desc())
        .all()
    )


def _lock(db: Session, team_id: UUID) -> Optional[Team]:
    return (
        db.query(Team)
        .execution_options(**INCLUDE_DELETED)
        .filter(Team.id == team_id)
        .populate_existing()
        .with_for_update()
        .first()
    )


def restore_team(db: Session, team_id: UUID, owner_id: UUID) -> Optional[Team]:
    """Undo a deletion; None if the team is erased or was not deleted. The caller commits."""
    from app.services.team_names import owner_has_team_named

    team = _lock(db, team_id)
    if team is None or team.deleted_at is None:
        return None
    while owner_has_team_named(db, owner_id, team.name):  # the name was free to use in the meantime
        team.name = f"{team.name[:240]} (restored)"
    team.deleted_at = None
    return team


def erase_team(db: Session, team_id: UUID) -> None:
    """Remove every row and file of the team, and commit. Raises, keeping the rows, if any would be left."""
    from app.models.alert_settings import AlertSettings

    # The files first: if the rows then fail, the next run does both again
    folder = Path(get_settings().REPORT_STORAGE_PATH) / str(team_id)
    if folder.exists():
        shutil.rmtree(folder)
    db.execute(
        delete(cast(Table, AlertSettings.__table__)).where(AlertSettings.__table__.c.team_id == team_id)
    )  # no cascade
    db.execute(delete(cast(Table, Team.__table__)).where(Team.__table__.c.id == team_id))
    left = {}
    for table, condition in team_tables(team_id):
        count = db.scalar(select(func.count()).select_from(table).where(condition))
        if count:
            left[table.name] = count
    if left:
        db.rollback()
        raise RuntimeError(f"Rows would be left after erasing team {team_id}: {left}")
    db.commit()
    logger.info("Erased team %s", team_id)


def erase_expired_teams(db: Session, now: Optional[datetime] = None) -> int:
    """Erase the teams whose time to undo is over. One failure does not hold up the others."""
    before = (now or datetime.now(timezone.utc)) - RETENTION
    due = db.query(Team.id).execution_options(**INCLUDE_DELETED).filter(Team.deleted_at <= before).all()
    erased, failed = 0, []
    for (team_id,) in due:
        try:
            team = _lock(db, team_id)
            if team is None or team.deleted_at is None:  # restored a moment ago
                db.rollback()
                continue
            erase_team(db, team_id)
            erased += 1
        except Exception:
            db.rollback()
            logger.exception("Could not erase team %s, the next run tries again", team_id)
            failed.append(str(team_id))
    if failed:
        raise RuntimeError(f"Could not erase {len(failed)} team(s): {', '.join(failed)}")
    return erased
