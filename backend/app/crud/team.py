"""CRUD operations for Team model."""

from app.crud.base import CRUDBase
from app.models.team import Team
from app.schemas.team import TeamCreate, TeamUpdate


class CRUDTeam(CRUDBase[Team, TeamCreate, TeamUpdate]):
    """CRUD operations for Team model. Teams are never looked up by name: names are per owner (HLX-054)."""


team = CRUDTeam(Team)
