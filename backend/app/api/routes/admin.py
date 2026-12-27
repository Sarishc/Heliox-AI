"""Admin API endpoints for system management and data ingestion."""

import logging
import secrets
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.models.stripe_meter_export import StripeMeterExport
from app.core.feature_flags import get_all_flags
from app.auth import sessions
from app.auth.admin_auth import require_admin
from app.auth.security import get_password_hash
from app.crud import user as crud_user
from app.models.audit_log import AuditLog
from app.models.user import User
from app.services.api_keys import rotate
from app.services.cost_ingestion import CostIngestionService, IngestionResult
from app.services.job_ingestion import JobIngestionService
from app.services.team_names import is_reserved
from app.models.team import Team
from app.models.team_api_key import TeamAPIKey
from app.models.api_usage import ApiUsage
from sqlalchemy import func
from app.schemas.team_api_key import (
    TeamAPIKeyCreate,
    TeamAPIKeyResponse,
    TeamAPIKeyCreateResponse,
)
from app.core.tenant import resolve_ingest_team_id
from app.core.audit import record_audit_event
from app.schemas.onboarding import OnboardingRequest, OnboardingResponse

logger = logging.getLogger(__name__)
settings = get_settings()

router = APIRouter()


class IngestionResponse(BaseModel):
    """Response schema for ingestion operations."""

    status: str
    message: str
    result: IngestionResult


@router.get(
    "/teams",
    response_model=list,
    status_code=status.HTTP_200_OK,
    summary="List all teams (admin only)",
)
def list_all_teams(
    db: Session = Depends(get_db),
    _: Any = Depends(require_admin),
) -> Any:
    teams = db.query(Team).all()
    return teams


@router.post(
    "/onboard",
    response_model=OnboardingResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Admin onboarding: create team + API key",
)
def admin_onboard_team(
    payload: OnboardingRequest,
    db: Session = Depends(get_db),
    _: Any = Depends(require_admin),
) -> Any:
    # Names are per owner (HLX-054): no check against other customers' teams, which would reveal them
    if is_reserved(payload.team_name):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Choose a different team name")
    team = Team(name=payload.team_name)
    db.add(team)
    db.commit()
    db.refresh(team)
    raw_key = TeamAPIKey.generate_key()
    new_key = TeamAPIKey(
        team_id=team.id,
        key_name=payload.api_key_name,
        key_hash=TeamAPIKey.hash_key(raw_key),
        is_active=True,
    )
    db.add(new_key)
    db.commit()
    record_audit_event(
        db,
        team_id=team.id,
        actor_type="admin",
        actor_id=None,
        action="team_onboarded",
        metadata={"team_name": team.name, "key_name": payload.api_key_name},
    )
    return OnboardingResponse(
        team_id=str(team.id),
        api_key=raw_key,
        message="Save this API key now; it will not be shown again.",
    )


@router.get(
    "/teams/{team_id}/api-keys",
    response_model=list[TeamAPIKeyResponse],
    status_code=status.HTTP_200_OK,
    summary="List team API keys",
    description="List API keys for a team (admin only).",
)
def list_team_api_keys(
    team_id: UUID,
    db: Session = Depends(get_db),
    _: Any = Depends(require_admin),
) -> Any:
    """
    List API keys for a given team.

    Requires admin API key.
    """
    team = db.query(Team).filter(Team.id == team_id).first()
    if not team:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Team {team_id} not found")

    keys = db.query(TeamAPIKey).filter(TeamAPIKey.team_id == team_id).all()
    return keys


@router.post(
    "/teams/{team_id}/api-keys",
    response_model=TeamAPIKeyCreateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create team API key",
    description="Create a new API key for a team (admin only).",
)
def create_team_api_key(
    team_id: UUID,
    payload: TeamAPIKeyCreate,
    db: Session = Depends(get_db),
    _: Any = Depends(require_admin),
) -> Any:
    """
    Create a new API key for a team.

    Returns the raw API key value only once.
    """
    if payload.team_id != team_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="team_id in path must match payload.team_id",
        )

    team = db.query(Team).filter(Team.id == team_id).first()
    if not team:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Team {team_id} not found")

    raw_key = TeamAPIKey.generate_key()
    key_hash = TeamAPIKey.hash_key(raw_key)

    new_key = TeamAPIKey(team_id=team_id, key_name=payload.key_name, key_hash=key_hash, is_active=True)

    db.add(new_key)
    db.commit()
    db.refresh(new_key)
    record_audit_event(
        db,
        team_id=team_id,
        actor_type="admin",
        actor_id=None,
        action="api_key_created",
        metadata={"key_name": payload.key_name},
    )

    logger.info("Created team API key", extra={"team_id": team_id, "key_name": payload.key_name})

    return TeamAPIKeyCreateResponse(
        id=new_key.id,
        team_id=team_id,
        key_name=new_key.key_name,
        api_key=raw_key,
        is_active=new_key.is_active,
        created_at=new_key.created_at,
    )


class APIKeyRotateRequest(BaseModel):
    """Request body for API key rotation."""

    new_key_name: str = Field(..., min_length=1, max_length=255)


@router.post(
    "/teams/{team_id}/api-keys/{key_id}/rotate",
    response_model=TeamAPIKeyCreateResponse,
    status_code=status.HTTP_200_OK,
    summary="Rotate team API key",
    description="Create new API key, revoke old. Returns new key once.",
)
def rotate_team_api_key(
    team_id: UUID,
    key_id: UUID,
    payload: APIKeyRotateRequest,
    db: Session = Depends(get_db),
    _: Any = Depends(require_admin),
) -> Any:
    """
    Rotate API key: create new key, deactivate old.
    Returns the new raw API key value only once.
    """
    old_key = db.query(TeamAPIKey).filter(TeamAPIKey.id == key_id, TeamAPIKey.team_id == team_id).first()
    if not old_key:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="API key not found for team")
    if not old_key.is_active:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="API key is revoked")
    new_key, raw_key = rotate(old_key, payload.new_key_name, None)
    db.add(new_key)
    db.commit()
    db.refresh(new_key)
    record_audit_event(
        db,
        team_id=team_id,
        actor_type="admin",
        actor_id=None,
        action="api_key_rotated",
        metadata={"old_key_id": str(key_id), "new_key_name": payload.new_key_name},
    )
    logger.info(
        "Rotated team API key",
        extra={
            "team_id": team_id,
            "key_id": key_id,
            "new_key_name": payload.new_key_name,
        },
    )
    return TeamAPIKeyCreateResponse(
        id=new_key.id,
        team_id=team_id,
        key_name=new_key.key_name,
        api_key=raw_key,
        is_active=new_key.is_active,
        created_at=new_key.created_at,
    )


@router.delete(
    "/teams/{team_id}/api-keys/{key_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke team API key",
    description="Deactivate a team API key (admin only).",
)
def revoke_team_api_key(
    team_id: UUID,
    key_id: UUID,
    db: Session = Depends(get_db),
    _: Any = Depends(require_admin),
) -> None:
    """
    Revoke (deactivate) an API key for a team.
    """
    key = db.query(TeamAPIKey).filter(TeamAPIKey.id == key_id, TeamAPIKey.team_id == team_id).first()

    if not key:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="API key not found for team")

    key.is_active = False
    db.commit()
    record_audit_event(
        db,
        team_id=team_id,
        actor_type="admin",
        actor_id=None,
        action="api_key_revoked",
        metadata={"key_id": str(key_id)},
    )

    logger.info("Revoked team API key", extra={"team_id": team_id, "key_id": key_id})


@router.post(
    "/ingest/cost/mock",
    response_model=IngestionResponse,
    status_code=status.HTTP_200_OK,
    summary="Ingest mock cost data",
    description="Load and ingest mock AWS cost data from JSON file into the database. "
    "Performs idempotent upserts based on (date, provider, gpu_type). "
    "DEV ONLY - Requires ENV=dev.",
)
def ingest_mock_cost_data(
    *,
    db: Session = Depends(get_db),
    team_id: UUID | None = Query(None, description="Team ID to associate with ingested cost data"),
    _: Any = Depends(require_admin),
) -> Any:
    """
    Ingest mock cost data into the database.

    Security: Only available in dev environment.

    This endpoint:
    1. Loads mock cost data from backend/app/data/mock_cost_export.json
    2. Validates the JSON structure and data types
    3. Normalizes provider and gpu_type strings (lowercase)
    4. Performs idempotent upserts to the cost_snapshots table
    5. Returns statistics on inserted/updated/failed records

    Authentication:
    - Requires X-API-Key header matching ADMIN_API_KEY environment variable

    Idempotency:
    - Records are upserted based on unique key (date, provider, gpu_type)
    - If record exists, only cost_usd is updated
    - Safe to run multiple times

    Returns:
        IngestionResponse with operation statistics

    Raises:
        400 Bad Request: If JSON is invalid or data validation fails
        401 Unauthorized: If API key is missing or invalid
        403 Forbidden: If ENV is not 'dev'
        500 Internal Server Error: If database operation fails
    """
    # Security: Only allow in dev environment
    if settings.ENV != "dev":
        logger.warning(f"Mock cost ingestion attempted in non-dev environment: {settings.ENV}")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Mock ingestion is only available in dev environment. Current: {settings.ENV}",
        )

    try:
        logger.info("Starting mock cost data ingestion")

        # Resolve team_id for ingestion (multi-tenant safe)
        resolved_team_id = resolve_ingest_team_id(team_id)

        # Initialize ingestion service
        ingestion_service = CostIngestionService(db)

        # Ingest data
        result = ingestion_service.ingest_cost_data(team_id=str(resolved_team_id))

        # Build response
        if result.failed > 0:
            # Partial success - some records failed
            logger.warning(f"Ingestion completed with errors: {result.failed} failed records")
            return IngestionResponse(
                status="partial_success",
                message=f"Ingested {result.inserted + result.updated} records, "
                f"{result.failed} failed. Check logs for details.",
                result=result,
            )
        else:
            # Full success
            logger.info(f"Ingestion successful: {result.inserted} inserted, " f"{result.updated} updated")
            return IngestionResponse(
                status="success",
                message=f"Successfully ingested {result.total_records} cost records. "
                f"{result.inserted} inserted, {result.updated} updated.",
                result=result,
            )

    except FileNotFoundError as e:
        logger.error(f"Cost data file not found: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cost data file not found: {str(e)}",
        )

    except ValidationError as e:
        logger.error(f"Cost data validation failed: {e}")
        # Extract user-friendly error messages
        errors = []
        for error in e.errors():
            loc = " -> ".join(str(x) for x in error["loc"])
            errors.append(f"{loc}: {error['msg']}")

        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "message": "Invalid cost data format",
                "errors": errors,
            },
        )

    except Exception as e:
        logger.error(f"Critical error during ingestion: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to ingest cost data. Check server logs for details.",
        )


@router.post(
    "/ingest/jobs/mock",
    response_model=dict,
    status_code=status.HTTP_200_OK,
    summary="Ingest mock job data",
    description="Load and ingest mock job metadata from JSON file. Creates teams and upserts jobs. "
    "DEV ONLY - Requires ENV=dev.",
)
def ingest_mock_job_data(
    *,
    db: Session = Depends(get_db),
    _: Any = Depends(require_admin),
) -> Any:
    """
    Ingest mock job metadata into the database.

    Security: Only available in dev environment.

    This endpoint:
    1. Loads mock job data from backend/app/data/mock_jobs.json
    2. Creates teams if they don't exist (by unique name)
    3. Upserts jobs by (team, job_id) (idempotent; never moves a job between teams)
    4. Validates timestamps (end_time >= start_time)
    5. Returns statistics on teams/jobs processed

    Authentication:
    - Requires X-API-Key header matching ADMIN_API_KEY

    Idempotency:
    - Teams are created only if they don't exist
    - Jobs are upserted on (team_id, job_id), unique per team
    - Safe to run multiple times

    Returns:
        Statistics on teams and jobs processed

    Raises:
        400 Bad Request: If JSON is invalid or validation fails
        401 Unauthorized: If API key is missing or invalid
        403 Forbidden: If ENV is not 'dev'
        500 Internal Server Error: If database operation fails
    """
    # Security: Only allow in dev environment
    if settings.ENV != "dev":
        logger.warning(f"Mock job ingestion attempted in non-dev environment: {settings.ENV}")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Mock ingestion is only available in dev environment. Current: {settings.ENV}",
        )

    try:
        logger.info("Starting mock job data ingestion")

        # Run async ingestion service in sync context
        import asyncio
        from sqlalchemy.ext.asyncio import AsyncSession as AsyncSessionClass
        from sqlalchemy.orm import sessionmaker
        from app.core.config import get_settings

        local_settings = get_settings()

        from app.core.db import make_async_engine

        async def run_ingestion():
            # Create async engine and session (UTC session zone, like the sync engine)
            engine = make_async_engine(local_settings.DATABASE_URL)
            async_session_maker = sessionmaker(engine, class_=AsyncSessionClass, expire_on_commit=False)

            async with async_session_maker() as session:
                ingestion_service = JobIngestionService(session)
                return await ingestion_service.ingest_jobs()

        # Run the async function
        result = asyncio.run(run_ingestion())

        if result["jobs"]["failed"] > 0:
            logger.warning(f"Job ingestion completed with errors: {result['jobs']['failed']} failed")
            return {
                "status": "partial_success",
                "message": (
                    f"Teams: {result['teams']['created']} created, {result['teams']['existing']} existing. "
                    f"Jobs: {result['jobs']['inserted']} inserted, {result['jobs']['updated']} updated, "
                    f"{result['jobs']['failed']} failed."
                ),
                "result": result,
            }
        else:
            logger.info(
                f"Job ingestion successful: "
                f"Teams: {result['teams']['created']} created, {result['teams']['existing']} existing. "
                f"Jobs: {result['jobs']['inserted']} inserted, {result['jobs']['updated']} updated."
            )
            return {
                "status": "success",
                "message": (
                    f"Successfully ingested {result['teams']['total']} teams and "
                    f"{result['jobs']['inserted'] + result['jobs']['updated']} jobs."
                ),
                "result": result,
            }

    except FileNotFoundError as e:
        logger.error(f"Job data file not found: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Job data file not found: {str(e)}",
        )

    except ValueError as e:
        logger.error(f"Job data validation failed: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid job data: {str(e)}",
        )

    except Exception as e:
        logger.error(f"Critical error during job ingestion: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to ingest job data. Check server logs for details.",
        )


@router.post(
    "/import/cost/csv",
    response_model=IngestionResponse,
    status_code=status.HTTP_200_OK,
    summary="Import GPU cost data from CSV",
    description="Upload and import GPU cost data from CSV file. "
    "Validates data and performs idempotent upserts. "
    "ADMIN ONLY - Requires X-API-Key header.",
)
def import_cost_csv(
    *,
    file: UploadFile = File(..., description="CSV file with cost data"),
    team_id: UUID | None = Query(None, description="Team ID to associate with ingested cost data"),
    db: Session = Depends(get_db),
    _: Any = Depends(require_admin),
) -> Any:
    """
    Import GPU cost data from CSV file.

    **CSV Format:**
    - Header row (required): `date,provider,gpu_type,cost_usd` (optional `team_id`)
    - Data rows: `YYYY-MM-DD,<provider>,<gpu_type>,<decimal>` (optional `<team_id>`)

    **Example CSV:**
    ```csv
    date,provider,gpu_type,cost_usd,team_id
    2024-01-01,AWS,A100,1245.67,00000000-0000-0000-0000-000000000000
    2024-01-01,AWS,H100,2189.45,00000000-0000-0000-0000-000000000000
    2024-01-02,GCP,A100,1150.00,00000000-0000-0000-0000-000000000000
    ```

    **Validation:**
    - Date format: YYYY-MM-DD
    - Provider: Non-empty string (will be lowercased)
    - GPU type: Non-empty string (will be lowercased)
    - Cost: Positive decimal number (will be rounded to 2 decimal places)

    **Idempotency:**
    - Records are upserted based on unique key (team_id, date, provider, gpu_type)
    - If record exists, only cost_usd is updated
    - Safe to upload the same file multiple times

    **Authentication:**
    - Requires X-API-Key header matching ADMIN_API_KEY environment variable

    **Returns:**
        IngestionResponse with operation statistics (total_records, inserted, updated, failed, errors)

    **Raises:**
        400 Bad Request: If CSV format is invalid, file is empty, or validation fails
        401 Unauthorized: If API key is missing or invalid
        413 Payload Too Large: If file exceeds size limit (configurable, default ~10MB)
        500 Internal Server Error: If database operation fails
    """
    # Validate file type
    if not file.filename:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No filename provided. Please upload a CSV file.",
        )

    if not file.filename.endswith(".csv"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid file type: {file.filename}. Only CSV files are supported.",
        )

    # Read file content (with size limit for safety)
    max_file_size = 10 * 1024 * 1024  # 10MB limit
    try:
        content = file.file.read(max_file_size + 1)
        if len(content) > max_file_size:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"File size exceeds limit of {max_file_size / 1024 / 1024:.0f}MB. "
                f"Please split large files into smaller chunks.",
            )

        # Decode CSV content
        csv_content = content.decode("utf-8")

    except UnicodeDecodeError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File encoding error. CSV file must be UTF-8 encoded.",
        )
    except Exception as e:
        logger.error(f"Error reading uploaded file: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error reading uploaded file. Please try again.",
        )

    if not csv_content.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="CSV file is empty. Please upload a file with data.",
        )

    try:
        logger.info(f"Starting CSV import from file: {file.filename}")

        # Resolve team_id for ingestion (multi-tenant safe)
        resolved_team_id = resolve_ingest_team_id(team_id)

        # Initialize ingestion service
        ingestion_service = CostIngestionService(db)

        # Import CSV data
        result = ingestion_service.ingest_cost_data_from_csv(csv_content, team_id=str(resolved_team_id))

        # Build response message
        if result.failed == 0:
            message = (
                f"Successfully imported {result.total_records} records: "
                f"{result.inserted} inserted, {result.updated} updated"
            )
            status_code = "success"
        else:
            message = (
                f"Import completed with {result.failed} error(s): "
                f"{result.inserted} inserted, {result.updated} updated, {result.failed} failed"
            )
            status_code = "partial_success"

        logger.info(f"CSV import complete: {message} (file: {file.filename})")

        return IngestionResponse(
            status=status_code,
            message=message,
            result=result,
        )

    except ValueError as e:
        # CSV validation errors - return clear error message
        logger.warning(f"CSV validation error: {e} (file: {file.filename})")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"CSV validation failed: {str(e)}",
        )
    except Exception as e:
        logger.error(f"Error during CSV import: {e} (file: {file.filename})", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The file could not be imported",
        )


@router.get(
    "/analytics/usage",
    response_model=list,
    summary="Usage analytics dashboard (admin)",
    description="Aggregated API usage by team and date for analytics dashboard.",
)
def get_usage_analytics(
    from_date: date | None = Query(None, description="Start date (YYYY-MM-DD)"),
    to_date: date | None = Query(None, description="End date (YYYY-MM-DD)"),
    db: Session = Depends(get_db),
    _: Any = Depends(require_admin),
) -> Any:
    """Usage analytics: API calls by team and date."""
    from datetime import datetime, timedelta

    to_d = to_date or datetime.now(timezone.utc).date()
    from_d = from_date or (to_d - timedelta(days=30))
    rows = (
        db.query(
            Team.name,
            ApiUsage.team_id,
            ApiUsage.date,
            ApiUsage.endpoint,
            func.sum(ApiUsage.count).label("count"),
        )
        .join(Team, Team.id == ApiUsage.team_id)
        .filter(ApiUsage.date >= from_d, ApiUsage.date <= to_d)
        .group_by(Team.name, ApiUsage.team_id, ApiUsage.date, ApiUsage.endpoint)
        .order_by(ApiUsage.date.desc(), func.sum(ApiUsage.count).desc())
        .limit(1000)
        .all()
    )
    return [
        {
            "team_name": r[0],
            "team_id": str(r[1]),
            "date": r[2].isoformat() if r[2] else None,
            "endpoint": r[3],
            "count": r[4],
        }
        for r in rows
    ]


@router.get(
    "/feature-flags",
    response_model=dict,
    summary="Feature flags (admin)",
    description="Return all feature flags and their current state.",
)
def get_feature_flags(
    _: Any = Depends(require_admin),
) -> dict:
    """Return all feature flags for admin visibility."""
    return get_all_flags()


@router.get(
    "/health",
    status_code=status.HTTP_200_OK,
    summary="Admin health check",
    description="Verify admin API is accessible and API key authentication is working.",
)
def admin_health_check(
    _: Any = Depends(require_admin),
) -> dict:
    """
    Admin health check endpoint.

    Verifies that:
    - Admin API is accessible
    - API key authentication is working

    Returns:
        Health status
    """
    return {
        "status": "ok",
        "message": "Admin API is healthy and authenticated",
    }


@router.get(
    "/activation",
    summary="Activation funnel (admin)",
    description=(
        "How many teams reached each first step (API key, data, dashboard view, alert) and the median "
        "hours from sign-up to it, and how many teams got no further. `days` keeps only recent sign-ups. "
        "The demo team is left out."
    ),
)
def get_activation(
    days: Optional[int] = Query(None, ge=1, le=3650, description="Only teams that signed up in the last N days"),
    db: Session = Depends(get_db),
    _: Any = Depends(require_admin),
) -> dict:
    from app.services.activation import summary

    platform = {team_id for (team_id,) in db.query(Team.id).filter(Team.platform_role.isnot(None)).all()}
    since = datetime.now(timezone.utc) - timedelta(days=days) if days else None
    return summary(db, exclude_team_ids=platform, since=since)


@router.post(
    "/weekly-report/send",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Trigger weekly report (admin)",
    description=(
        "Send the weekly report now to every team that has it switched on, whatever day and hour it chose. "
        "For testing and demos."
    ),
)
def trigger_weekly_report(
    _: Any = Depends(require_admin),
) -> dict:
    """Queue weekly report task. Reports are sent to teams with Slack or email alerts configured."""
    from app.tasks.slack_tasks import send_weekly_report_task

    result = send_weekly_report_task.delay(all_teams=True)
    return {
        "status": "queued",
        "message": "Weekly report task queued",
        "task_id": result.id,
    }


class StripeMeteringExportRequest(BaseModel):
    """Request body for Stripe metering export."""

    export_date: Optional[date] = Field(
        default=None,
        alias="date",
        description="Date to export (YYYY-MM-DD). Defaults to yesterday.",
    )
    dry_run: bool = Field(
        default=False,
        description="If true, do not call Stripe or persist exports. For testing.",
    )


@router.post(
    "/stripe-metering/export",
    status_code=status.HTTP_200_OK,
    summary="Export usage to Stripe metering (admin)",
    description="Manually trigger Stripe metering export for a date. Idempotent and retry-safe.",
)
def export_stripe_metering(
    payload: StripeMeteringExportRequest,
    db: Session = Depends(get_db),
    _: Any = Depends(require_admin),
) -> dict:
    """
    Export usage rollups to Stripe Billing Meter Events.

    Use for testing or backfilling. Dry run shows what would be exported without calling Stripe.
    """
    from datetime import timedelta
    from app.services.stripe_metering import export_usage_to_stripe

    export_date = payload.export_date or (date.today() - timedelta(days=1))
    result = export_usage_to_stripe(db, export_date, dry_run=payload.dry_run)
    return {
        "status": "success" if result["failed"] == 0 else "partial",
        "export_date": export_date.isoformat(),
        "dry_run": payload.dry_run,
        **result,
    }


@router.get(
    "/stripe-metering/exports",
    status_code=status.HTTP_200_OK,
    summary="List Stripe metering exports (admin)",
    description="Recent export attempts for debugging.",
)
def list_stripe_meter_exports(
    export_date: date | None = Query(None, description="Filter by export date (YYYY-MM-DD)"),
    limit: int = Query(50, ge=1, le=500),
    db: Session = Depends(get_db),
    _: Any = Depends(require_admin),
) -> list:
    """List recent Stripe meter export records for debugging."""
    q = db.query(StripeMeterExport).order_by(StripeMeterExport.created_at.desc())
    if export_date:
        q = q.filter(StripeMeterExport.export_date == export_date)
    rows = q.limit(limit).all()
    return [
        {
            "team_id": str(r.team_id),
            "export_date": r.export_date.isoformat() if r.export_date else None,
            "event_type": r.event_type,
            "quantity": r.quantity,
            "status": r.status,
            "error_message": (
                r.error_message[:200] + "..." if r.error_message and len(r.error_message) > 200 else r.error_message
            ),
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


class AccountRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255, description="The account's sign-in email")


class EnableAccountRequest(AccountRequest):
    cancel_password: bool = Field(
        False,
        description="Set after a leaked password: the old one stops working and the person sets a new one by email",
    )


class AccountKey(BaseModel):
    id: UUID
    team_id: UUID
    key_name: str


class AccountStatus(BaseModel):
    email: str
    is_active: bool
    sessions_ended: int = 0
    active_keys_created: list[AccountKey] = Field(
        description="API keys this person made that still work: they belong to the team, so revoke them separately"
    )


def _set_account_active(db: Session, email: str, active: bool, admin: Any, password_hash: Optional[str] = None) -> User:
    user = crud_user.get_by_email(db, email=email.strip())
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No account has this email")
    if isinstance(admin, User) and admin.id == user.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You can't change your own account here")
    if password_hash:
        user.hashed_password = password_hash
    if user.is_active != active:
        user.is_active = active
        by_person = isinstance(admin, User)
        for membership in user.memberships:
            db.add(
                AuditLog(
                    team_id=membership.team_id,
                    actor_type="admin",
                    actor_id=str(admin.id) if by_person else None,
                    action="account_enabled" if active else "account_disabled",
                    event_metadata={"user_id": str(user.id), "email": user.email},
                )
            )
    db.commit()
    return user


def _account_status(db: Session, user: User, sessions_ended: int = 0) -> AccountStatus:
    keys = (
        db.query(TeamAPIKey)
        .filter(TeamAPIKey.created_by_user_id == user.id, TeamAPIKey.is_active.is_(True))
        .order_by(TeamAPIKey.created_at)
        .all()
    )
    return AccountStatus(
        email=user.email,
        is_active=user.is_active,
        sessions_ended=sessions_ended,
        active_keys_created=[AccountKey(id=key.id, team_id=key.team_id, key_name=key.key_name) for key in keys],
    )


@router.post(
    "/accounts/disable",
    response_model=AccountStatus,
    summary="Disable a person's account (admin)",
    description=(
        "Ends the person's sessions and refuses every way to sign in. Their teams, data and API keys stay; the "
        "answer lists the keys they made that still work. Safe to repeat."
    ),
)
def disable_account(payload: AccountRequest, db: Session = Depends(get_db), admin: Any = Depends(require_admin)) -> Any:
    user = _set_account_active(db, payload.email, False, admin)
    try:
        ended = sessions.close_all_sessions(user)
    except HTTPException as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail="The account is disabled, but its sessions could not be ended. Send the request again.",
        ) from exc
    return _account_status(db, user, ended)


@router.post(
    "/accounts/enable",
    response_model=AccountStatus,
    summary="Enable a disabled account (admin)",
    description="The person can sign in again. Sessions from before stay ended.",
)
def enable_account(
    payload: EnableAccountRequest, db: Session = Depends(get_db), admin: Any = Depends(require_admin)
) -> Any:
    new_hash = get_password_hash(secrets.token_urlsafe(32)) if payload.cancel_password else None
    return _account_status(db, _set_account_active(db, payload.email, True, admin, new_hash))


@router.get(
    "/config-health",
    status_code=status.HTTP_200_OK,
    summary="Config health check (admin only)",
    description=(
        "Returns which optional external services are configured. "
        "Does NOT expose secret values — only boolean presence. "
        "Use this to verify the deployment is wired up correctly."
    ),
)
def config_health(
    _: Any = Depends(require_admin),
) -> Any:
    """
    Return a dict indicating which services are configured.

    Checks only for presence of required keys, never exposes their values.
    """
    has_stripe = bool(settings.STRIPE_SECRET_KEY)
    from app.services.email_notifications import email_delivery_mode, is_email_configured

    has_email = is_email_configured()
    email_to_outbox = email_delivery_mode() == "dev_outbox"
    has_google_oauth = bool(settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET)

    # AWS availability: boto3 must be importable (it's in requirements.txt)
    try:
        import boto3  # noqa: F401

        aws_sdk_available = True
    except ImportError:
        aws_sdk_available = False

    return {
        "stripe": has_stripe,
        "email": has_email,
        "aws_available": aws_sdk_available,
        "google_oauth": has_google_oauth,
        "notes": {
            "stripe": (
                "Stripe payments enabled" if has_stripe else "STRIPE_SECRET_KEY not set — billing endpoints return 503"
            ),
            "email": (
                "Dev mail outbox: emails are written to EMAIL_DEV_OUTBOX_DIR, not sent"
                if email_to_outbox
                else (
                    "Transactional email enabled"
                    if has_email
                    else "RESEND_API_KEY and SMTP_HOST not set — forgot-password/resend-verification return 503"
                )
            ),
            "aws_available": (
                "boto3 SDK installed" if aws_sdk_available else "boto3 not installed — AWS integration unavailable"
            ),
            "google_oauth": (
                "Google OAuth enabled"
                if has_google_oauth
                else "GOOGLE_CLIENT_ID/SECRET not set — Google login unavailable"
            ),
        },
    }
