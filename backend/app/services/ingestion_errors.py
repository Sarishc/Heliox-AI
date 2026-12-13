"""Record and list rejected ingest requests per team (HLX-083)."""

from datetime import datetime, timezone
from typing import Iterable, List
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models.ingestion_error import IngestionError
from app.models.team_api_key import TeamAPIKey

MAX_ENTRIES_PER_TEAM = 500
MAX_REASON_LENGTH = 1000
MAX_PROBLEMS = 5


def summarize(errors: Iterable[dict]) -> str:
    """Field paths and messages only. Never the submitted value: it may be a secret."""
    problems: List[str] = []
    total = 0
    for err in errors:
        total += 1
        if len(problems) < MAX_PROBLEMS:
            path = ".".join(str(p) for p in err.get("loc", ()) if p != "body") or "body"
            problems.append(f"{path}: {err.get('msg', 'invalid')}")
    text = "; ".join(problems)
    if total > len(problems):
        text += f"; and {total - len(problems)} more"
    return text[:MAX_REASON_LENGTH]


def record_rejection(db: Session, api_key: TeamAPIKey, endpoint: str, reason: str) -> None:
    db.add(
        IngestionError(
            team_id=api_key.team_id,
            api_key_id=api_key.id,
            key_name=api_key.key_name,
            endpoint=endpoint,
            reason=reason[:MAX_REASON_LENGTH],
            # set here, not by the database: now() has one-second resolution on SQLite and is the
            # transaction start on PostgreSQL, so a burst would tie and pruning could drop the newest
            created_at=datetime.now(timezone.utc),
        )
    )
    db.flush()
    keep = (
        select(IngestionError.id)
        .where(IngestionError.team_id == api_key.team_id)
        .order_by(IngestionError.created_at.desc(), IngestionError.id.desc())
        .limit(MAX_ENTRIES_PER_TEAM)
    )
    db.execute(
        delete(IngestionError).where(
            IngestionError.team_id == api_key.team_id, IngestionError.id.not_in(keep.scalar_subquery())
        )
    )
    db.commit()


def list_errors(db: Session, team_id: UUID, limit: int) -> List[IngestionError]:
    return list(
        db.scalars(
            select(IngestionError)
            .where(IngestionError.team_id == team_id)
            .order_by(IngestionError.created_at.desc(), IngestionError.id.desc())
            .limit(limit)
        )
    )
