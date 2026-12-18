"""Ingestion error log: the team's refused ingest requests, for its admins (HLX-083)."""

from datetime import datetime
from typing import Any, List, Optional, Union
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth.rbac import get_team_id_from_context, require_team_admin_or_api_key
from app.auth.team_resolution import TeamContext
from app.core.db import get_db
from app.models.team_api_key import TeamAPIKey
from app.services.ingest_rejections import KEEP_PER_TEAM, list_for_team

router = APIRouter()


class RejectionReason(BaseModel):
    field: str
    message: str


class IngestRejectionItem(BaseModel):
    id: UUID
    received_at: datetime
    endpoint: str
    key_name: str
    api_key_id: Optional[UUID]
    rejected_count: int
    reasons: List[RejectionReason]


class IngestRejectionList(BaseModel):
    items: List[IngestRejectionItem]
    kept_per_team: int = KEEP_PER_TEAM


@router.get(
    "/errors",
    response_model=IngestRejectionList,
    summary="Rejected ingestion requests for your team",
    description=(
        "Newest first. One entry per ingest request your API keys sent that Heliox refused in whole or in "
        f"part, with the reasons. Submitted values are not stored. The newest {KEEP_PER_TEAM} are kept. "
        "Team owners and admins only."
    ),
)
def list_ingestion_errors(
    limit: int = Query(100, ge=1, le=KEEP_PER_TEAM),
    db: Session = Depends(get_db),
    ctx: Union[TeamAPIKey, TeamContext] = Depends(require_team_admin_or_api_key),
) -> Any:
    team_id = get_team_id_from_context(ctx)
    return {
        "items": [
            {
                "id": r.id,
                "received_at": r.created_at,
                "endpoint": r.endpoint,
                "key_name": r.key_name,
                "api_key_id": r.api_key_id,
                "rejected_count": r.rejected_count,
                "reasons": r.reasons or [],
            }
            for r in list_for_team(db, team_id, limit=limit)
        ]
    }
