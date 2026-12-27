"""Ingestion endpoints for GPU usage and costs."""

import logging
from typing import Any

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.security import verify_team_api_key
from app.core.tenant import get_effective_team_id
from app.core.usage_tracking import record_api_usage
from app.models.team_api_key import TeamAPIKey
from app.crud import job as crud_job
from app.schemas.job import JobIngestRequest
from app.schemas.ingest import UsageIngestRequest, CostIngestRequest
from app.services import ingest_rejections
from app.services.usage_ingestion import UsageIngestionService
from app.services.cost_ingestion import CostIngestionService, CostDataRecord

logger = logging.getLogger(__name__)

router = APIRouter()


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
    if result.failed:
        ingest_rejections.record(
            db,
            api_key,
            endpoint="POST /api/v1/ingest/cost",
            rejected_count=result.failed,
            reasons=ingest_rejections.reasons_from_service(result.errors),
        )
    record_api_usage(db, team_id=team_id, endpoint="ingest_cost")
    return {"status": "success", "result": result}


@router.post(
    "/jobs",
    status_code=status.HTTP_200_OK,
    summary="Send job runs",
    description="Send training and inference runs, so spend can be split by model and project (team scoped).",
)
def ingest_jobs(
    payload: JobIngestRequest,
    db: Session = Depends(get_db),
    api_key: TeamAPIKey = Depends(verify_team_api_key),
) -> Any:
    team_id = get_effective_team_id(api_key)
    inserted, updated = crud_job.upsert_for_team(db, team_id=team_id, records=payload.jobs)
    record_api_usage(db, team_id=team_id, endpoint="ingest_jobs")
    return {"status": "success", "result": {"inserted": inserted, "updated": updated, "total": len(payload.jobs)}}
