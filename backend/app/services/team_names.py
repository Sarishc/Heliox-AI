"""Team names are unique per owner, not across all customers (HLX-054).

A global unique name told anyone who tried a name whether another customer used it. Now a name
only has to differ from the other teams the same person owns (ignoring case). Names the platform
uses to find its own teams are reserved.
"""

from typing import Optional
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.team import Team
from app.models.team_member import TeamMember, TeamRole

DEMO_TEAM_NAME = "Acme ML Platform"
LOAD_TEST_TEAM_NAME = "LoadTest"
DEMO_ROLE = "demo"
LOAD_TEST_ROLE = "load_test"
RESERVED = frozenset(n.lower() for n in (DEMO_TEAM_NAME, LOAD_TEST_TEAM_NAME))


def _key(name: str) -> str:
    """How names are compared: case and surrounding spaces don't count (the same rule in SQL)."""
    return name.strip().lower()


def is_reserved(name: str) -> bool:
    return _key(name) in RESERVED


def platform_team(db: Session, role: str) -> Optional[Team]:
    """The platform's own demo or load-test team, found by its role, never by its name."""
    return db.query(Team).filter(Team.platform_role == role).order_by(Team.created_at).first()


def owner_has_team_named(db: Session, user_id: UUID, name: str, exclude_team_id: Optional[UUID] = None) -> bool:
    query = (
        db.query(Team.id)
        .join(TeamMember, TeamMember.team_id == Team.id)
        .filter(
            TeamMember.user_id == user_id,
            TeamMember.role == TeamRole.OWNER,
            func.lower(func.trim(Team.name)) == _key(name),
        )
    )
    if exclude_team_id is not None:
        query = query.filter(Team.id != exclude_team_id)
    return db.query(query.exists()).scalar()


def check_team_name(db: Session, user_id: UUID, name: str, exclude_team_id: Optional[UUID] = None) -> None:
    """Refuse a reserved name, or one the same owner already uses for another team."""
    if is_reserved(name):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Choose a different team name")
    if owner_has_team_named(db, user_id, name, exclude_team_id):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You already have a team with this name")


def team_owner_ids(db: Session, team_id: UUID) -> list[UUID]:
    rows = db.query(TeamMember.user_id).filter(TeamMember.team_id == team_id, TeamMember.role == TeamRole.OWNER)
    return [user_id for (user_id,) in rows.all()]
