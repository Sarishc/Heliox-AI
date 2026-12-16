"""Sessions that are valid for one team only."""

from typing import Any, Mapping

from sqlalchemy.orm import Session

from app.models.team_member import TeamMember
from app.models.user import User

ONLY_TEAM_CLAIM = "only_team"


def session_allowed(db: Session, payload: Mapping[str, Any], user: User) -> bool:
    """
    False when a one-team session belongs to an account that is no longer in exactly that team.

    A session reaches every team its user belongs to. One opened through a team's own identity
    provider is limited to that team, so it ends when the account joins another team or leaves this one.
    """
    only_team = payload.get(ONLY_TEAM_CLAIM)
    if only_team is None:
        return True
    rows = db.query(TeamMember.team_id).filter(TeamMember.user_id == user.id).all()
    return {str(team_id) for (team_id,) in rows} == {str(only_team)}
