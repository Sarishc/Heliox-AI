"""Per-team log of rejected ingestion requests (HLX-083).

When a request to POST /api/v1/ingest/* carries a valid team API key but Heliox refuses its records,
one row is kept: endpoint, key, time, how many records were refused, and up to 20 reasons
(field path and message). The submitted records are not stored: they are the team's data and
may be large. A message can still name the one value it complains about, cut to 300 characters. Requests without a valid key are not logged here (no team to show them to).

Recording is best effort: a failure to log never changes the ingestion response.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

from fastapi import Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.models.ingest_rejection import IngestRejection
from app.models.team_api_key import TeamAPIKey

logger = logging.getLogger(__name__)

KEEP_PER_TEAM = 500
MAX_REASONS = 20
MAX_MESSAGE = 300
MAX_FIELD = 200  # paths can contain keys chosen by the sender
_RECORD_LISTS = ("records", "metrics")


def is_ingest_path(path: str) -> bool:
    return path.startswith(f"{get_settings().API_V1_PREFIX}/ingest/")


def _field_path(loc: Sequence[Any]) -> str:
    parts = [p for p in loc if p != "body"]
    out = ""
    for p in parts:
        out += f"[{p}]" if isinstance(p, int) else (f".{p}" if out else str(p))
    return out[:MAX_FIELD] or "request body"


def reasons_from_validation(errors: Sequence[Dict[str, Any]]) -> List[Dict[str, str]]:
    """{field, message} for each validation error, without the submitted input."""
    return [
        {
            # Malformed JSON reports a character offset as its location, not a field
            "field": "request body" if e.get("type") == "json_invalid" else _field_path(e.get("loc", ())),
            "message": str(e.get("msg", "invalid"))[:MAX_MESSAGE],
        }
        for e in list(errors)[:MAX_REASONS]
    ]


# Database driver errors quote the SQL and its parameters (the submitted values): never log those
_DB_ERROR = re.compile(r"\[SQL:|\[parameters:|psycopg|sqlite3\.|IntegrityError|DataError|OperationalError|sqlalche\.me")
DB_ERROR_MESSAGE = "Could not be saved: the database rejected this record"


def reasons_from_service(errors: Sequence[str]) -> List[Dict[str, str]]:
    """Cost ingestion reports 'Record N: message' (N counts from 1)."""
    out = []
    for raw in list(errors)[:MAX_REASONS]:
        m = re.match(r"Record (\d+): (.*)", raw, re.S)
        field = f"records[{int(m.group(1)) - 1}]" if m else "records"
        message = m.group(2) if m else raw
        if _DB_ERROR.search(message):
            message = DB_ERROR_MESSAGE
        out.append({"field": field, "message": message[:MAX_MESSAGE]})
    return out


def records_in_body(body: Any) -> int:
    """How many records a refused request carried (a 422 saves none of them)."""
    if isinstance(body, dict):
        for name in _RECORD_LISTS:
            if isinstance(body.get(name), list):
                return len(body[name])
    return 0


def record(
    db: Session,
    api_key: TeamAPIKey,
    endpoint: str,
    rejected_count: int,
    reasons: List[Dict[str, str]],
) -> Optional[IngestRejection]:
    """Store one rejection and keep only the newest KEEP_PER_TEAM rows for the team."""
    try:
        row = IngestRejection(
            team_id=api_key.team_id,
            api_key_id=api_key.id,
            key_name=api_key.key_name,
            endpoint=endpoint[:100],
            rejected_count=max(int(rejected_count), 0),
            reasons=reasons,
            # Set here, not by the database: now() is fixed for a whole transaction (and second-precision
            # on SQLite), and ties would make "newest first" and the pruning below arbitrary
            created_at=datetime.now(timezone.utc),
        )
        db.add(row)
        db.flush()
        stale = db.scalars(
            select(IngestRejection.id)
            .where(IngestRejection.team_id == api_key.team_id, IngestRejection.id != row.id)
            .order_by(IngestRejection.created_at.desc(), IngestRejection.id.desc())
            .offset(KEEP_PER_TEAM - 1)  # the new row is always kept
        ).all()
        if stale:
            db.query(IngestRejection).filter(IngestRejection.id.in_(stale)).delete(synchronize_session=False)
        db.commit()
        return row
    except Exception:
        logger.exception("Could not record an ingestion rejection")
        db.rollback()
        return None


def _team_key(db: Session, raw_key: str) -> Optional[TeamAPIKey]:
    key = db.scalar(
        select(TeamAPIKey).where(TeamAPIKey.key_hash == TeamAPIKey.hash_key(raw_key), TeamAPIKey.is_active.is_(True))
    )
    return key if key is not None and key.verify_key(raw_key) else None


def record_validation_rejection(request: Request, errors: Sequence[Dict[str, Any]], body: Any) -> None:
    """Called from the 422 handler for POST /ingest/* requests that carry an API key."""
    raw_key = request.headers.get("X-API-Key")
    if request.method != "POST" or not raw_key or not is_ingest_path(request.url.path):
        return
    # The handler runs outside dependency injection: honour get_db overrides (tests) the same way
    db_factory = request.app.dependency_overrides.get(get_db, get_db)
    gen = db_factory()
    try:
        db = next(gen)
        key = _team_key(db, raw_key)
        if key is None:
            return
        record(
            db,
            key,
            endpoint=f"POST {request.url.path}",
            rejected_count=records_in_body(body),
            reasons=reasons_from_validation(errors),
        )
    except Exception:
        logger.exception("Could not record an ingestion rejection")
    finally:
        gen.close()


def list_for_team(db: Session, team_id, limit: int = 100) -> List[IngestRejection]:
    return list(
        db.scalars(
            select(IngestRejection)
            .where(IngestRejection.team_id == team_id)
            .order_by(IngestRejection.created_at.desc(), IngestRejection.id.desc())
            .limit(limit)
        )
    )
