"""Load and remove sample data in a team that has no data of its own (HLX-076)."""

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth.rbac import require_team_admin_or_api_key
from app.auth.team_resolution import TeamContext, verify_team_api_key_or_session
from app.core.audit import record_change
from app.core.db import get_db
from app.core.tenant import get_effective_team_id
from app.models.team import Team
from app.models.team_api_key import TeamAPIKey
from app.models.team_member import TeamMember, TeamRole
from app.services.sample_data import SampleDataRefused, clear_sample_data, load_sample_data

router = APIRouter()


class SampleDataStatus(BaseModel):
    loaded: bool
    loaded_at: datetime | None = None
    can_manage: bool = False  # may this caller load and remove it?


def _status(db: Session, auth_ctx: TeamAPIKey | TeamContext) -> SampleDataStatus:
    team_id = get_effective_team_id(auth_ctx)
    loaded_at = db.query(Team.sample_data_loaded_at).filter(Team.id == team_id).scalar()
    can_manage = isinstance(auth_ctx, TeamAPIKey) or (
        db.query(TeamMember.id)
        .filter(
            TeamMember.team_id == team_id,
            TeamMember.user_id == auth_ctx.user_id,
            TeamMember.role.in_([TeamRole.OWNER, TeamRole.ADMIN]),
        )
        .first()
        is not None
    )
    return SampleDataStatus(loaded=loaded_at is not None, loaded_at=loaded_at, can_manage=can_manage)


@router.get("", response_model=SampleDataStatus, summary="Is the team looking at sample data?")
def get_sample_data(
    db: Session = Depends(get_db),
    auth_ctx: TeamAPIKey | TeamContext = Depends(verify_team_api_key_or_session),
) -> Any:
    return _status(db, auth_ctx)


@router.post("", response_model=SampleDataStatus, summary="Load sample data (team admins)")
def load(
    db: Session = Depends(get_db),
    auth_ctx: TeamAPIKey | TeamContext = Depends(require_team_admin_or_api_key),
) -> Any:
    """
    Fill an empty team with a made-up month of GPU costs, usage and jobs. Refused with 409 once the
    team has data of its own. The first real data the team sends removes the sample.
    """
    team_id = get_effective_team_id(auth_ctx)
    try:
        loaded = load_sample_data(db, team_id)
    except SampleDataRefused as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    db.commit()
    if loaded:
        record_change(db, auth_ctx, "sample_data_loaded")
    return _status(db, auth_ctx)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT, summary="Remove sample data (team admins)")
def remove(
    db: Session = Depends(get_db),
    auth_ctx: TeamAPIKey | TeamContext = Depends(require_team_admin_or_api_key),
) -> None:
    """Remove the sample data. Real data is never touched."""
    removed = clear_sample_data(db, get_effective_team_id(auth_ctx))
    db.commit()
    if removed:
        record_change(db, auth_ctx, "sample_data_removed")
