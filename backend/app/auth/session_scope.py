"""Sessions that are valid for one team only."""

from typing import Any, Mapping, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.team_member import TeamMember
from app.models.user import User

ONLY_TEAM_CLAIM = "only_team"


def session_allowed(db: Session, payload: Mapping[str, Any], user: User) -> bool:
    """
    False when a one-team session belongs to an account that is no longer a member of that team.

    A session opened with a password reaches every team its user belongs to. One opened through a team's own
    identity provider reaches only that team, whatever other teams the account joins, and ends if the
    account leaves it.
    """
    only_team = payload.get(ONLY_TEAM_CLAIM)
    if only_team is None:
        return True
    try:
        team_id = UUID(str(only_team))
    except ValueError:
        return False
    return db.query(TeamMember).filter(TeamMember.user_id == user.id, TeamMember.team_id == team_id).first() is not None


def claimed_team(payload: Mapping[str, Any]) -> Optional[UUID]:
    """The one team a session is limited to, or None for a session that reaches all of its user's teams."""
    only_team = payload.get(ONLY_TEAM_CLAIM)
    return UUID(str(only_team)) if only_team is not None else None
