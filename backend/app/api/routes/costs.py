"""Cost snapshot endpoints."""

import csv
import gzip
import io
import zlib
from datetime import date as date_type, datetime, timedelta, timezone, date
from decimal import Decimal
from typing import Any, List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.rbac import require_team_admin_or_api_key
from app.auth.team_resolution import TeamContext, verify_team_api_key_or_session
from app.core.currency import REFUSED
from app.core.db import get_db
from app.core.gpu_names import canonical_gpu, is_gpu
from app.core.tenant import get_effective_team_id
from app.core.usage_tracking import record_api_usage
from app.crud import cost_snapshot as crud_cost
from app.integrations.focus import Charges, is_focus, read_file as read_focus
from app.models.cost import CostSnapshot as CostSnapshotModel
from app.models.team_api_key import TeamAPIKey
from app.schemas.cost import CostSnapshot, CostSnapshotCreate
from app.services.cost_ingestion import CostDataRecord, CostIngestionService, CsvRowError
from app.services.gpu_cost_attribution import attribute_cost_by_project, measure_idle_waste
from app.services.reservations import save_from_bill
from app.services.sample_data import clear_sample_data
from pydantic import BaseModel
from app.services.activation import record as record_activation

router = APIRouter()

CSV_IMPORT_MAX_BYTES = 10 * 1024 * 1024
CSV_IMPORT_MAX_UNPACKED_BYTES = 100 * 1024 * 1024
# A day found in two files would count only the second: an upload replaces the days it has
TOO_BIG = "The file exceeds the {} limit. Compress it as .gz, or split it so that no day is in two files."
# Rows are stored in one request and one commit, so the count is bounded too
CSV_IMPORT_MAX_ROWS = 20_000
CENT = Decimal("0.01")


class CsvImportResponse(BaseModel):
    """Outcome of a team CSV upload: what was stored and which rows were refused, with reasons."""

    imported: int
    updated: int
    rejected: List[CsvRowError]
    rejected_count: int
    refunds_left_out_usd: float = 0


@router.get("/kpis", summary="Get cost KPI metrics")
def get_cost_kpis(
    db: Session = Depends(get_db),
    api_key: TeamAPIKey | TeamContext = Depends(verify_team_api_key_or_session),
) -> Any:
    """Executive KPI summary derived from cost snapshots."""
    team_id = get_effective_team_id(api_key)
    if isinstance(api_key, TeamContext):  # a person opening the dashboard, not a script with a key
        if record_activation(db, team_id, "first_dashboard_view"):
            db.commit()
    today = date.today()
    month_start = today.replace(day=1)
    last_month_start = (month_start - timedelta(days=1)).replace(day=1)
    # Compare like with like: the same number of days into last month, not the whole month
    last_month_end = min(month_start - timedelta(days=1), last_month_start + (today - month_start))

    mtd = (
        db.query(func.coalesce(func.sum(CostSnapshotModel.cost_usd), 0))
        .filter(
            CostSnapshotModel.team_id == team_id,
            CostSnapshotModel.date >= month_start,
            CostSnapshotModel.date <= today,
        )
        .scalar()
        or 0
    )

    last_month = (
        db.query(func.coalesce(func.sum(CostSnapshotModel.cost_usd), 0))
        .filter(
            CostSnapshotModel.team_id == team_id,
            CostSnapshotModel.date >= last_month_start,
            CostSnapshotModel.date <= last_month_end,
        )
        .scalar()
        or 0
    )

    billed = (
        db.query(CostSnapshotModel.gpu_type)
        .filter(
            CostSnapshotModel.team_id == team_id,
            CostSnapshotModel.date >= month_start,
        )
        .distinct()
    )
    gpu_count = len({canonical_gpu(name) for (name,) in billed if is_gpu(name)})

    total_all_time = (
        db.query(func.coalesce(func.sum(CostSnapshotModel.cost_usd), 0))
        .filter(
            CostSnapshotModel.team_id == team_id,
        )
        .scalar()
        or 0
    )

    # Newest day that has data: lets the UI say how current the numbers are (HLX-086).
    data_through = db.query(func.max(CostSnapshotModel.date)).filter(CostSnapshotModel.team_id == team_id).scalar()
    as_of = data_through.isoformat() if isinstance(data_through, date) else None

    mtd_float = float(mtd)
    last_month_float = float(last_month)
    comparable = last_month_float > 0 and _history_covers(db, team_id, last_month_start)
    change = round((mtd_float - last_month_float) / last_month_float * 100, 1) if comparable else None

    if not total_all_time:
        return []

    return [
        {
            "label": "GPU Spend (MTD)",
            "value": mtd_float,
            "format": "currency",
            "change": change,
            "changeLabel": "vs same days last month" if comparable else "since the 1st",
            "asOf": as_of,
        },
        {
            "label": "Active GPU Types",
            "value": gpu_count,
            "format": "number",
            "change": None,
            "changeLabel": "with spend this month",
            "asOf": as_of,
        },
        {
            "label": "Total Spend (All Time)",
            "value": float(total_all_time),
            "format": "currency",
            "change": None,
            "changeLabel": "since your first import",
            "asOf": as_of,
        },
    ]


def _history_covers(db: Session, team_id: UUID, start: date_type) -> bool:
    """Whether the team already had spend by `start`. A period that began before its data is no yardstick."""
    first = db.query(func.min(CostSnapshotModel.date)).filter(CostSnapshotModel.team_id == team_id).scalar()
    return first is not None and first <= start


def _resource_breakdown(db: Session, team_id: UUID, start: date_type, end: date_type) -> dict:
    """
    Spend and measured utilisation per (provider, gpu_type), against the previous period of the
    same length. Built on the shared attribution service, so the figures agree with the
    idle-waste and recommendation endpoints.
    """
    days = (end - start).days + 1
    current = measure_idle_waste(db, team_id, start, end)
    previous = measure_idle_waste(db, team_id, start - timedelta(days=days), start - timedelta(days=1))
    previous_cost = {(g.provider, g.gpu_type): g.cost_usd for g in previous.groups}
    comparable = _history_covers(db, team_id, start - timedelta(days=days))

    rows = []
    for group in current.groups:
        before = previous_cost.get((group.provider, group.gpu_type), 0.0)
        measured = group.allocated_hours > 0
        rows.append(
            {
                "id": f"{group.provider}-{group.gpu_type}",
                "provider": group.provider,
                "gpu_type": group.gpu_type,
                "cost_usd": round(group.cost_usd, 2),
                "previous_cost_usd": round(before, 2),
                # No earlier spend, or data for only part of that period: nothing fair to compare with
                "change_percent": (
                    round((group.cost_usd - before) / before * 100, 1) if comparable and before > 0 else None
                ),
                # Hours and utilisation come from the agent; without it they are unknown
                "allocated_gpu_hours": round(group.allocated_hours, 2) if measured else None,
                "busy_gpu_hours": round(group.busy_hours, 2) if measured else None,
                "utilization_percent": round(group.utilization * 100, 1) if measured else None,
                "idle_waste_usd": round(group.idle_waste_usd, 2),
                "days_with_spend": group.days,
                "days_with_agent_data": group.measured_days,
            }
        )

    total, previous_total, allocated = current.total_cost_usd, previous.total_cost_usd, current.allocated_hours
    return {
        "start_date": start,
        "end_date": end,
        "summary": {
            "total_cost_usd": round(total, 2),
            "previous_total_cost_usd": round(previous_total, 2),
            "change_percent": (
                round((total - previous_total) / previous_total * 100, 1) if comparable and previous_total > 0 else None
            ),
            "cost_per_allocated_gpu_hour_usd": (
                round(current.measured_cost_usd / allocated, 2) if allocated > 0 else None
            ),
            "allocated_gpu_hours": round(allocated, 2) if allocated > 0 else None,
            "utilization_percent": (round(current.busy_hours / allocated * 100, 1) if allocated > 0 else None),
            # None, not 0, when the agent measured nothing: the waste is unknown then
            "idle_waste_usd": (round(current.idle_waste_usd, 2) if allocated > 0 else None),
            "resource_count": len(rows),
        },
        "resources": rows,
    }


@router.get("/resources", summary="Spend and utilisation by provider and GPU type")
def get_resource_breakdown(
    db: Session = Depends(get_db),
    start_date: date_type = Query(..., description="Start date (inclusive)"),
    end_date: date_type = Query(..., description="End date (inclusive)"),
    api_key: TeamAPIKey | TeamContext = Depends(verify_team_api_key_or_session),
) -> Any:
    """Per (provider, GPU type): spend, change against the previous period, hours, utilisation, idle waste."""
    if end_date < start_date:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="end_date must be >= start_date")
    return _resource_breakdown(db, get_effective_team_id(api_key), start_date, end_date)


class DailyCost(BaseModel):
    date: date_type
    cost_usd: float


@router.get("/daily", response_model=List[DailyCost], summary="Total spend per day")
def get_daily_costs(
    db: Session = Depends(get_db),
    start_date: date_type = Query(..., description="Start date (inclusive)"),
    end_date: date_type = Query(..., description="End date (inclusive)"),
    api_key: TeamAPIKey | TeamContext = Depends(verify_team_api_key_or_session),
) -> Any:
    """Total spend for each day that has any, oldest first."""
    if end_date < start_date:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="end_date must be >= start_date")
    rows = (
        db.query(CostSnapshotModel.date, func.sum(CostSnapshotModel.cost_usd))
        .filter(
            CostSnapshotModel.team_id == get_effective_team_id(api_key),
            CostSnapshotModel.date >= start_date,
            CostSnapshotModel.date <= end_date,
        )
        .group_by(CostSnapshotModel.date)
        .order_by(CostSnapshotModel.date)
    )
    return [DailyCost(date=day, cost_usd=round(float(cost), 2)) for day, cost in rows]


class DailyGpuCost(DailyCost):
    gpu_type: str


@router.get(
    "/daily-by-gpu",
    response_model=List[DailyGpuCost],
    summary="Spend per day and GPU type",
)
def get_daily_costs_by_gpu(
    db: Session = Depends(get_db),
    start_date: date_type = Query(..., description="Start date (inclusive)"),
    end_date: date_type = Query(..., description="End date (inclusive)"),
    api_key: TeamAPIKey | TeamContext = Depends(verify_team_api_key_or_session),
) -> Any:
    """Spend for each day and GPU type that has any, oldest first. Every spelling of a GPU counts as one type."""
    if end_date < start_date:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="end_date must be >= start_date",
        )
    rows = (
        db.query(
            CostSnapshotModel.date,
            CostSnapshotModel.gpu_type,
            func.sum(CostSnapshotModel.cost_usd),
        )
        .filter(
            CostSnapshotModel.team_id == get_effective_team_id(api_key),
            CostSnapshotModel.date >= start_date,
            CostSnapshotModel.date <= end_date,
        )
        .group_by(CostSnapshotModel.date, CostSnapshotModel.gpu_type)
    )
    totals: dict[tuple[date_type, str], float] = {}
    for day, name, cost in rows:
        key = (day, canonical_gpu(name))
        totals[key] = totals.get(key, 0.0) + float(cost)
    return [
        DailyGpuCost(date=day, gpu_type=gpu, cost_usd=round(cost, 2)) for (day, gpu), cost in sorted(totals.items())
    ]


@router.get("/top-models", summary="Get top GPU types by cost")
def get_top_models(
    db: Session = Depends(get_db),
    api_key: TeamAPIKey | TeamContext = Depends(verify_team_api_key_or_session),
) -> Any:
    """Top GPU types by cost (last 30 days), with agent-measured hours and utilisation."""
    team_id = get_effective_team_id(api_key)
    today = date.today()
    return [
        {
            "id": row["id"],
            "model": row["gpu_type"],
            "provider": row["provider"],
            "daysWithSpend": row["days_with_spend"],
            "hours": row["allocated_gpu_hours"],
            "cost": row["cost_usd"],
            "utilizationPercent": row["utilization_percent"],
        }
        for row in _resource_breakdown(db, team_id, today - timedelta(days=29), today)["resources"][:10]
    ]


@router.get("/top-projects", summary="Get top projects by cost")
def get_top_projects(
    db: Session = Depends(get_db),
    start_date: Optional[date_type] = Query(None, description="Start date (inclusive), 30 days ago if left out"),
    end_date: Optional[date_type] = Query(None, description="End date (inclusive), today if left out"),
    api_key: TeamAPIKey | TeamContext = Depends(verify_team_api_key_or_session),
) -> Any:
    """
    The ten projects with the highest attributed cost (last 30 days unless dates are given). Spend is split between projects
    as in /analytics/cost/by-model. `project` is null for jobs that name none; spend that no job
    explains is left out.
    """
    end = end_date or date.today()
    start = start_date or end - timedelta(days=29)
    if end < start:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="end_date must be >= start_date",
        )
    projects = attribute_cost_by_project(db, get_effective_team_id(api_key), start, end)
    return [
        {
            "id": p.project or "",
            "project": p.project,
            "cost": round(p.cost_usd, 2),
            "gpuHours": round(p.gpu_hours, 1),
            "jobs": p.job_count,
        }
        for p in projects[:10]
    ]


@router.get("/", response_model=List[CostSnapshot], summary="List cost snapshots")
def list_cost_snapshots(
    db: Session = Depends(get_db),
    start_date: Optional[date_type] = Query(None, description="Start date (inclusive)"),
    end_date: Optional[date_type] = Query(None, description="End date (inclusive)"),
    provider: Optional[str] = Query(None, description="Filter by provider"),
    skip: int = 0,
    limit: int = 100,
    api_key: TeamAPIKey | TeamContext = Depends(verify_team_api_key_or_session),
) -> Any:
    """
    Retrieve cost snapshots with optional date range filter.
    """
    team_id = get_effective_team_id(api_key)
    if start_date and end_date:
        if provider:
            snapshots = crud_cost.get_by_provider(
                db,
                provider=provider,
                start_date=start_date,
                end_date=end_date,
                team_id=team_id,
            )
        else:
            snapshots = crud_cost.get_by_date_range(db, start_date=start_date, end_date=end_date, team_id=team_id)
    else:
        snapshots = crud_cost.get_multi(db, skip=skip, limit=limit, team_id=team_id)
    return snapshots


@router.post(
    "/",
    response_model=CostSnapshot,
    status_code=status.HTTP_201_CREATED,
    summary="Create a cost snapshot",
)
def create_cost_snapshot(
    *,
    db: Session = Depends(get_db),
    snapshot_in: CostSnapshotCreate,
    api_key: TeamAPIKey | TeamContext = Depends(require_team_admin_or_api_key),
) -> Any:
    """
    Create new cost snapshot.
    """
    team_id = get_effective_team_id(api_key)
    clear_sample_data(db, team_id)
    try:
        snapshot = crud_cost.create(db, obj_in=snapshot_in.model_copy(update={"team_id": team_id}))
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A cost snapshot for this date, provider and GPU type already exists",
        )
    return snapshot


def _focus_rows(charges: Charges) -> List[tuple[int, CostDataRecord]]:
    """A FOCUS bill added up per finished day and GPU type, for import like any other CSV."""
    refuse = charges.currencies - {"USD"}
    if refuse:
        raise ValueError(f"The file has amounts in {', '.join(sorted(refuse)) or 'an unknown currency'}. {REFUSED}.")
    today = datetime.now(timezone.utc).date()
    costs = {
        key: round(cost, 2) for key, cost in sorted(charges.daily_costs().items()) if key[1] < today and cost >= CENT
    }
    if not costs:
        raise ValueError("The file has no costs for a finished day.")
    return [
        (0, CostDataRecord(date=day, provider=provider, gpu_type=gpu, cost_usd=cost))
        for (provider, day, gpu), cost in costs.items()
    ]


@router.post(
    "/import-csv",
    response_model=CsvImportResponse,
    summary="Import cost rows from a CSV file (team admins)",
)
def import_cost_csv(
    *,
    file: UploadFile = File(
        ..., description="CSV (or .csv.gz) with columns date,provider,gpu_type,cost_usd, or a FOCUS bill"
    ),
    db: Session = Depends(get_db),
    auth_ctx: TeamAPIKey | TeamContext = Depends(require_team_admin_or_api_key),
) -> Any:
    """
    Import daily GPU cost rows for the caller's team. Valid rows are stored, bad rows are
    rejected with their row number and reason. Re-uploading the same file stores nothing new
    (rows are keyed by team, date, provider and GPU type). A team_id column, if present, must
    match the caller's team.
    """
    team_id = auth_ctx.team_id
    content = file.file.read(CSV_IMPORT_MAX_BYTES + 1)
    if len(content) > CSV_IMPORT_MAX_BYTES:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=TOO_BIG.format("10 MB"))
    if content.startswith(b"\x1f\x8b"):
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(content)) as packed:
                content = packed.read(CSV_IMPORT_MAX_UNPACKED_BYTES + 1)
        except (OSError, EOFError, zlib.error):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The .gz file is damaged.")
        if len(content) > CSV_IMPORT_MAX_UNPACKED_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=TOO_BIG.format("100 MB, unpacked,")
            )
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The CSV must be UTF-8 encoded.")
    if not text.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The CSV file is empty.")

    refunds = Decimal(0)
    try:
        if is_focus(next(csv.reader([text.partition("\n")[0]]), [])):
            del text
            charges = read_focus(io.TextIOWrapper(io.BytesIO(content), encoding="utf-8-sig", newline=""))
            refunds = charges.refunds
            records, rejected = _focus_rows(charges), list[CsvRowError]()
            save_from_bill(db, team_id, charges, before=datetime.now(timezone.utc).date())
        else:
            records, rejected = CostIngestionService.parse_csv_rows(text)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if not records:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"message": "No valid rows in the CSV.", "rejected": [r.model_dump() for r in rejected[:100]]},
        )

    if len(records) > CSV_IMPORT_MAX_ROWS:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File has more than {CSV_IMPORT_MAX_ROWS:,} rows. Split it into smaller files.",
        )

    inserted, updated, refused = CostIngestionService(db).ingest_csv_rows(records, str(team_id))
    record_api_usage(db, team_id=team_id, endpoint="import_cost_csv")
    rejected = sorted(rejected + refused, key=lambda r: r.row)
    return CsvImportResponse(
        imported=inserted,
        updated=updated,
        rejected=rejected[:100],
        rejected_count=len(rejected),
        refunds_left_out_usd=round(float(refunds), 2),
    )


@router.get("/total", response_model=dict, summary="Get total cost aggregated")
def get_total_cost(
    *,
    db: Session = Depends(get_db),
    start_date: date_type = Query(..., description="Start date (inclusive)"),
    end_date: date_type = Query(..., description="End date (inclusive)"),
    api_key: TeamAPIKey | TeamContext = Depends(verify_team_api_key_or_session),
) -> Any:
    """
    Get total cost for a date range.
    """
    team_id = get_effective_team_id(api_key)
    total = crud_cost.get_total_cost(db, start_date=start_date, end_date=end_date, team_id=team_id)
    return {"start_date": start_date, "end_date": end_date, "total_cost_usd": total}


@router.get("/{snapshot_id}", response_model=CostSnapshot, summary="Get a cost snapshot by ID")
def read_cost_snapshot(
    *,
    db: Session = Depends(get_db),
    snapshot_id: UUID,
    api_key: TeamAPIKey | TeamContext = Depends(verify_team_api_key_or_session),
) -> Any:
    """
    Get cost snapshot by ID. Scoped by team at DB level.
    """
    team_id = get_effective_team_id(api_key)
    snapshot = crud_cost.get_by_team(db, id=snapshot_id, team_id=team_id)
    if not snapshot:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cost snapshot not found")
    return snapshot


@router.delete(
    "/{snapshot_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a cost snapshot",
)
def delete_cost_snapshot(
    *,
    db: Session = Depends(get_db),
    snapshot_id: UUID,
    api_key: TeamAPIKey | TeamContext = Depends(require_team_admin_or_api_key),
) -> None:
    """
    Delete a cost snapshot. Scoped by team at DB level.
    """
    team_id = get_effective_team_id(api_key)
    if not crud_cost.delete_by_team(db, id=snapshot_id, team_id=team_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Cost snapshot not found")
