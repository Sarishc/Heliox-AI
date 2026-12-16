"""Available integrations catalog endpoint."""

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, status

from app.auth.deps import get_current_user_optional
from app.auth.team_resolution import select_session_team
from app.core.security import get_team_api_key_optional
from app.core.tenant import get_effective_team_id, require_team_access
from app.models.team_api_key import TeamAPIKey
from app.models.team_member import TeamRole
from app.integrations.registry import integration_registry
from app.core.db import get_db
from sqlalchemy.orm import Session

router = APIRouter()


@router.get(
    "",
    summary="List available integrations",
    description="Return the catalog of cloud integrations that can be connected.",
)
def get_plugins(
    team_id: UUID | None = None,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user_optional),
    team_api_key: TeamAPIKey | None = Depends(get_team_api_key_optional),
    x_team_id: str | None = Header(None, alias="X-Team-Id"),
) -> Any:
    if current_user:
        if not current_user.is_active:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Inactive user",
            )
        if team_id is None:
            # Default to the team the request acts on
            team_id = select_session_team(db, current_user, x_team_id)
            if team_id is None:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="team_id is required for user-based access",
                )
        require_team_access(
            db,
            user=current_user,
            team_id=team_id,
            allowed_roles=[TeamRole.OWNER, TeamRole.ADMIN],
        )
    else:
        effective_team_id = get_effective_team_id(team_api_key)
        if team_id and effective_team_id != team_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="team_id does not match API key",
            )
    return {"integrations": integration_registry.list_available()}
