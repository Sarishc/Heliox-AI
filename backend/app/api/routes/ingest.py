"""Ingestion endpoints for GPU usage and costs."""

import logging
from typing import Any, Callable, Optional, Union

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.concurrency import run_in_threadpool
from fastapi.routing import APIRoute
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.auth.rbac import get_team_id_from_context, require_team_admin_or_api_key
from app.auth.team_resolution import TeamContext
from app.core.logging import get_request_id
from app.core.security import _get_team_api_key_by_value, verify_team_api_key
from app.core.tenant import get_effective_team_id
from app.core.usage_tracking import record_api_usage
from app.models.team_api_key import TeamAPIKey
from app.schemas.ingest import UsageIngestRequest, CostIngestRequest
from app.services import ingestion_errors
from app.services.usage_ingestion import UsageIngestionService
from app.services.cost_ingestion import CostIngestionService, CostDataRecord

logger = logging.getLogger(__name__)


class _LoggingRoute(APIRoute):
    """Record a rejected request body (422) in the calling team's ingestion error log (HLX-083).

    Body validation runs before the route function, so the team is found here from the key header.
    The response is unchanged, and an unknown key logs nothing.
    """

    def get_route_handler(self) -> Callable:
        original = super().get_route_handler()

        async def handler(request: Request) -> Response:
            try:
                return await original(request)
            except RequestValidationError as exc:
                # blocking database work: keep it off the event loop
                await run_in_threadpool(_log_rejection, request, exc)
                raise

        return handler


def _log_rejection(request: Request, exc: RequestValidationError) -> None:
    raw_key = request.headers.get("x-api-key")
    if not raw_key:
        return
    get_session = request.app.dependency_overrides.get(get_db, get_db)
    gen = get_session()
    try:
        db = next(gen)
        api_key = _get_team_api_key_by_value(raw_key, db, get_request_id())
        endpoint = request.url.path.rstrip("/").rsplit("/", 1)[-1]
        ingestion_errors.record_rejection(db, api_key, endpoint, ingestion_errors.summarize(exc.errors()))
    except Exception:  # an invalid key, or a logging failure, must never change the 422 the caller gets
        logger.warning("could not record rejected ingest request", exc_info=True)
    finally:
        gen.close()


router = APIRouter(route_class=_LoggingRoute)


class IngestionErrorOut(BaseModel):
    id: str
    endpoint: str
    key_name: Optional[str] = None
    reason: str
    created_at: Any


class IngestionErrorsResponse(BaseModel):
    errors: list[IngestionErrorOut]


@router.get(
    "/errors",
    response_model=IngestionErrorsResponse,
    summary="Rejected ingest requests for your team",
    description="Newest first: which endpoint, which key, why. Field names only, never the submitted values.",
)
def get_ingestion_errors(
    limit: int = Query(50, ge=1, le=200),
    db: Session = Depends(get_db),
    auth_ctx: Union[TeamAPIKey, TeamContext] = Depends(require_team_admin_or_api_key),
) -> Any:
    rows = ingestion_errors.list_errors(db, get_team_id_from_context(auth_ctx), limit)
    return {
        "errors": [
            {
                "id": str(r.id),
                "endpoint": r.endpoint,
                "key_name": r.key_name,
                "reason": r.reason,
                "created_at": r.created_at,
            }
            for r in rows
        ]
    }


@router.post(
    "/usage",
    status_code=status.HTTP_200_OK,
    summary="Ingest GPU usage metrics",
    description="Ingest GPU usage samples and aggregate into daily snapshots.",
)
def ingest_usage(
    payload: UsageIngestRequest,
    db: Session = Depends(get_db),
    api_key: TeamAPIKey = Depends(verify_team_api_key),
) -> Any:
    team_id = get_effective_team_id(api_key)
    service = UsageIngestionService(db)
    result = service.ingest_usage_metrics(team_id=team_id, metrics=payload.metrics)
    record_api_usage(db, team_id=team_id, endpoint="ingest_usage")
    return {"status": "success", "result": result}


@router.post(
    "/cost",
    status_code=status.HTTP_200_OK,
    summary="Ingest GPU cost data",
    description="Ingest GPU cost records (team scoped).",
)
def ingest_cost(
    payload: CostIngestRequest,
    db: Session = Depends(get_db),
    api_key: TeamAPIKey = Depends(verify_team_api_key),
) -> Any:
    team_id = get_effective_team_id(api_key)
    service = CostIngestionService(db)
    records = [
        CostDataRecord(
            team_id=str(team_id),
            date=record.date,
            provider=record.provider,
            gpu_type=record.gpu_type,
            cost_usd=record.cost_usd,
        )
        for record in payload.records
    ]
    result = service.ingest_cost_records(records=records, team_id=str(team_id))
    record_api_usage(db, team_id=team_id, endpoint="ingest_cost")
    return {"status": "success", "result": result}
