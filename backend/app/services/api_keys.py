"""API keys belong to the team, not to whoever made them (HLX-023, HLX-109).

A key goes on working when its creator leaves, so no pipeline stops by surprise. It is flagged
instead, because that person may still know it: owners and admins rotate or revoke it.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

from sqlalchemy import and_
from sqlalchemy.orm import Session

from app.models.team_api_key import TeamAPIKey
from app.models.team_member import TeamMember
from app.models.user import User

logger = logging.getLogger(__name__)

REMIND_BEFORE = timedelta(days=7)


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def keys_with_creator(db: Session, team_id: UUID) -> list[tuple[TeamAPIKey, Optional[str], bool]]:
    """(key, email of its creator, whether the creator has left the team or was disabled)."""
    rows = (
        db.query(TeamAPIKey, User.email, User.is_active, TeamMember.id)
        .outerjoin(User, User.id == TeamAPIKey.created_by_user_id)
        .outerjoin(
            TeamMember,
            and_(TeamMember.user_id == TeamAPIKey.created_by_user_id, TeamMember.team_id == TeamAPIKey.team_id),
        )
        .filter(TeamAPIKey.team_id == team_id)
        .order_by(TeamAPIKey.is_active.desc(), TeamAPIKey.created_at.desc())
        .all()
    )
    return [(key, email, email is not None and not (active and member)) for key, email, active, member in rows]


def rotate(key: TeamAPIKey, name: str, user_id: Optional[UUID]) -> tuple[TeamAPIKey, str]:
    """Deactivate the key and return its replacement with the new secret.

    The replacement can do no more than the old key, and lasts as long as the old one was made for.
    """
    raw_key = TeamAPIKey.generate_key()
    now = datetime.now(timezone.utc)
    expires_at = now + (_utc(key.expires_at) - _utc(key.created_at)) if key.expires_at else None
    key.is_active = False
    replacement = TeamAPIKey(
        team_id=key.team_id,
        key_name=name,
        key_hash=TeamAPIKey.hash_key(raw_key),
        is_active=True,
        scope=key.scope,
        expires_at=expires_at,
        created_by_user_id=user_id,
    )
    return replacement, raw_key


async def remind_of_expiring_keys(db: Session, now: Optional[datetime] = None) -> int:
    """Tell each team once, a week ahead, that a key stops working. Returns the reminders delivered."""
    from app.services.integration_health import _deliver

    now = now or datetime.now(timezone.utc)
    keys = (
        db.query(TeamAPIKey)
        .filter(
            TeamAPIKey.is_active.is_(True),
            TeamAPIKey.expiry_reminded_at.is_(None),
            TeamAPIKey.expires_at > now,
            TeamAPIKey.expires_at <= now + REMIND_BEFORE,
        )
        .all()
    )
    delivered = 0
    for key in keys:
        subject = f"Heliox: the API key {key.key_name} expires on {key.expires_at:%Y-%m-%d}"
        lines = [
            "Anything that uses it stops sending data then.",
            "Open Settings in Heliox to rotate it, and put the new key where the old one is used.",
        ]
        try:
            if not await _deliver(db, key.team_id, subject, lines):
                continue  # no Slack or email set up, or it failed: tried again tomorrow
            key.expiry_reminded_at = now
            db.commit()
            delivered += 1
        except Exception:  # one team's broken channel must not stop the others
            db.rollback()
            logger.exception("Could not remind team %s of an expiring API key", key.team_id)
    return delivered
