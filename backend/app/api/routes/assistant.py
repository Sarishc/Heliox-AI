"""Assistant query endpoint."""

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.auth.team_resolution import TeamContext, verify_team_api_key_or_session
from app.core.db import get_db
from app.core.tenant import get_effective_team_id
from app.core.usage_tracking import record_api_usage
from app.models.team_api_key import TeamAPIKey
from app.schemas.assistant import AssistantQueryRequest, AssistantQueryResponse
from app.services.assistant import AssistantQueryService

logger = logging.getLogger(__name__)

router = APIRouter()


@router.post(
    "/query",
    response_model=AssistantQueryResponse,
    summary="Query Heliox analytics with natural language",
)
def query_assistant(
    payload: AssistantQueryRequest,
    db: Session = Depends(get_db),
    team_api_key: TeamAPIKey | TeamContext = Depends(verify_team_api_key_or_session),
) -> Any:
    team_id = get_effective_team_id(team_api_key)
    service = AssistantQueryService(db)
    try:
        response = service.handle(team_id=team_id, question=payload.question)
    except Exception as exc:
        logger.error(f"Assistant query failed: {exc}", exc_info=True)
        raise HTTPException(status_code=500, detail="The assistant could not answer this question") from exc
    record_api_usage(db, team_id=team_id, endpoint="assistant_query")
    return response
