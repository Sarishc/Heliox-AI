"""GPUs paid for in advance: how much of them is used, and when they end."""

from datetime import date, timedelta
from decimal import Decimal
from typing import Any, List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field, field_validator, model_validator
from pydantic_core import PydanticCustomError
from sqlalchemy.orm import Session

from app.auth.rbac import is_team_admin, require_team_admin_or_api_key
from app.auth.team_resolution import TeamContext, verify_team_api_key_or_session
from app.core.audit import record_change
from app.core.db import get_db
from app.core.gpu_names import canonical_gpu, is_gpu
from app.core.tenant import get_effective_team_id
from app.models.gpu_reservation import GpuReservation
from app.models.team_api_key import TeamAPIKey
from app.services.reservations import ReservationUse, reservation_uses, today_utc
from app.services.sample_data import clear_sample_data

router = APIRouter()

MAX_DAYS = 92
MAX_RESERVATIONS = 200


class DayOut(BaseModel):
    date: date
    paid_usd: float
    working_usd: float
    idle_usd: float
    unused_usd: float
    measured: bool


class ReservationOut(BaseModel):
    id: UUID
    name: str
    provider: str
    gpu_type: str
    gpu_count: Optional[int]
    usd_per_gpu_hour: Optional[float]
    starts_on: Optional[date]
    ends_on: Optional[date]
    days_left: Optional[int] = Field(description="Whole days until it ends; negative once it has")
    from_bill: bool = Field(description="Found in a cloud bill rather than entered")
    measured_by: Optional[str] = Field(description="bill, machines or jobs; null if nothing shows its use")
    paid_usd: float
    working_usd: float = Field(description="Paid for GPUs that were busy; from a bill, for GPUs that were running")
    idle_usd: float = Field(description="Paid for GPUs that were on and did nothing")
    unused_usd: float = Field(description="Paid for GPUs that no machine used")
    not_measured_usd: float
    unused_pct: Optional[float] = Field(description="Of what was paid on measured days")
    days: List[DayOut]


class ReservationsOut(BaseModel):
    can_manage: bool
    start_date: date
    end_date: date
    paid_usd: float
    idle_usd: float
    unused_usd: float
    reservations: List[ReservationOut]


class ReservationIn(BaseModel):
    name: str = Field(..., max_length=200)
    provider: str = Field(..., max_length=100)
    gpu_type: str = Field(..., max_length=100)
    gpu_count: int = Field(..., ge=1, le=100_000)
    usd_per_gpu_hour: Decimal = Field(..., gt=0, le=1000, max_digits=10, decimal_places=6)
    starts_on: date
    ends_on: date = Field(description="The last day it covers")

    @field_validator("name", "provider", "gpu_type")
    @classmethod
    def _filled(cls, value: str) -> str:
        if not value.strip():
            raise PydanticCustomError("required", "must not be empty")
        return value.strip()

    @model_validator(mode="after")
    def _dates_and_gpu(self) -> "ReservationIn":
        if self.ends_on < self.starts_on:
            raise PydanticCustomError("dates", "The end date is before the start date")
        self.provider, self.gpu_type = self.provider.lower(), canonical_gpu(self.gpu_type)
        if not is_gpu(self.gpu_type):
            raise PydanticCustomError("gpu", "Name the GPU, such as H100")
        return self


def _out(use: ReservationUse, today: date) -> ReservationOut:
    r = use.reservation
    share = use.unused_share
    return ReservationOut(
        id=r.id,
        name=r.name,
        provider=r.provider,
        gpu_type=r.gpu_type,
        gpu_count=r.gpu_count,
        usd_per_gpu_hour=None if r.usd_per_gpu_hour is None else float(r.usd_per_gpu_hour),
        starts_on=r.starts_on,
        ends_on=r.ends_on,
        days_left=(r.ends_on - today).days if r.ends_on else None,
        from_bill=r.external_id is not None,
        measured_by=use.measured_by,
        paid_usd=round(use.total("paid_usd"), 2),
        working_usd=round(use.total("working_usd"), 2),
        idle_usd=round(use.total("idle_usd"), 2),
        unused_usd=round(use.total("unused_usd"), 2),
        not_measured_usd=round(sum(d.paid_usd for d in use.days if not d.measured_by), 2),
        unused_pct=None if share is None else round(share * 100, 1),
        days=[
            DayOut(
                date=d.date,
                paid_usd=round(d.paid_usd, 2),
                working_usd=round(d.working_usd, 2),
                idle_usd=round(d.idle_usd, 2),
                unused_usd=round(d.unused_usd, 2),
                measured=d.measured_by is not None,
            )
            for d in use.days
        ],
    )


@router.get("", response_model=ReservationsOut, summary="Prepaid GPUs and how much of them is used")
def list_reservations(
    start_date: Optional[date] = Query(None, description="First day; default 30 finished days"),
    end_date: Optional[date] = Query(None, description="Last day; default yesterday"),
    db: Session = Depends(get_db),
    auth_ctx: TeamAPIKey | TeamContext = Depends(verify_team_api_key_or_session),
) -> Any:
    today = today_utc()
    end = min(end_date or today, today - timedelta(days=1))
    start = start_date or end - timedelta(days=29)
    if start > end:
        raise HTTPException(status_code=422, detail="Choose a period with at least one finished day.")
    if (end - start).days >= MAX_DAYS:
        raise HTTPException(status_code=422, detail=f"Choose a period of at most {MAX_DAYS} days.")
    uses = [_out(use, today) for use in reservation_uses(db, get_effective_team_id(auth_ctx), start, end)]
    uses.sort(key=lambda r: (-r.unused_usd - r.idle_usd, r.name))
    return ReservationsOut(
        can_manage=isinstance(auth_ctx, TeamAPIKey) or is_team_admin(db, auth_ctx),
        start_date=start,
        end_date=end,
        paid_usd=round(sum(r.paid_usd for r in uses), 2),
        idle_usd=round(sum(r.idle_usd for r in uses), 2),
        unused_usd=round(sum(r.unused_usd for r in uses), 2),
        reservations=uses,
    )


@router.post("", status_code=201, summary="Add a reservation (team admins)")
def add_reservation(
    wanted: ReservationIn,
    db: Session = Depends(get_db),
    auth_ctx: TeamAPIKey | TeamContext = Depends(require_team_admin_or_api_key),
) -> Any:
    team_id = get_effective_team_id(auth_ctx)
    if db.query(GpuReservation.id).filter_by(team_id=team_id).count() >= MAX_RESERVATIONS:
        raise HTTPException(
            status_code=409, detail=f"A team can have {MAX_RESERVATIONS} reservations. Remove one first."
        )
    clear_sample_data(db, team_id)
    reservation = GpuReservation(team_id=team_id, **wanted.model_dump())
    db.add(reservation)
    db.commit()
    record_change(db, auth_ctx, "reservation_added", wanted.model_dump(mode="json"))
    return {"id": reservation.id}


@router.delete("/{reservation_id}", status_code=204, summary="Remove a reservation (team admins)")
def remove_reservation(
    reservation_id: UUID,
    db: Session = Depends(get_db),
    auth_ctx: TeamAPIKey | TeamContext = Depends(require_team_admin_or_api_key),
) -> Response:
    team_id = get_effective_team_id(auth_ctx)
    found = db.query(GpuReservation).filter_by(id=reservation_id, team_id=team_id).first()
    if found is None:
        raise HTTPException(status_code=404, detail="This reservation doesn't exist.")
    if found.external_id is not None:
        raise HTTPException(status_code=409, detail="This one comes from your cloud bill, so it would come back.")
    name = found.name
    db.delete(found)
    db.commit()
    record_change(db, auth_ctx, "reservation_removed", {"name": name})
    return Response(status_code=204)
