"""Profit per customer: what they pay, what serving them costs, and the prices that go into it."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field, field_validator
from pydantic_core import PydanticCustomError
from sqlalchemy.orm import Session

from app.auth.rbac import require_team_admin_or_api_key
from app.auth.team_resolution import TeamContext, verify_team_api_key_or_session
from app.core.audit import record_change
from app.core.db import get_db
from app.core.tenant import get_effective_team_id
from app.models.customer_margin import CustomerRevenue, ModelPrice
from app.models.team_api_key import TeamAPIKey
from app.services.customer_margins import CustomerMargin, margin_report
from app.services.sample_data import clear_sample_data

router = APIRouter()

MAX_DAYS = 92
MAX_ROWS = 1000


class ModelUseOut(BaseModel):
    model_name: str
    cost_usd: float
    requests: int


class CustomerMarginOut(BaseModel):
    customer_id: Optional[str]
    name: str
    revenue_usd: Optional[float]
    gpu_cost_usd: float
    api_cost_usd: float
    cost_usd: float
    margin_usd: Optional[float]
    margin_pct: Optional[float]
    status: str = Field(description="loss, thin, healthy or no_revenue")
    requests: int
    tokens: int
    models: List[ModelUseOut]


class MarginReportOut(BaseModel):
    start_date: date
    end_date: date
    revenue_usd: float
    cost_usd: float
    margin_usd: float
    margin_pct: Optional[float]
    customers: List[CustomerMarginOut]
    untagged: CustomerMarginOut = Field(description="Requests that name no customer")
    gpu_spend_usd: float
    other_gpu_spend_usd: float = Field(description="GPU spend that no request accounts for, such as training")
    days_without_cost: int


def _money(value: Optional[float]) -> Optional[float]:
    return None if value is None else round(value, 2)


def _customer(c: CustomerMargin) -> CustomerMarginOut:
    return CustomerMarginOut(
        customer_id=c.customer_id,
        name=c.name,
        revenue_usd=_money(c.revenue_usd),
        gpu_cost_usd=round(c.gpu_cost_usd, 2),
        api_cost_usd=round(c.api_cost_usd, 2),
        cost_usd=round(c.cost_usd, 2),
        margin_usd=_money(c.margin_usd),
        margin_pct=None if c.margin_pct is None else round(c.margin_pct, 1),
        status=c.status,
        requests=c.requests,
        tokens=c.tokens,
        models=[
            ModelUseOut(model_name=m.model_name, cost_usd=round(m.cost_usd, 2), requests=m.requests) for m in c.models
        ],
    )


@router.get("", response_model=MarginReportOut, summary="Profit per customer")
def get_margins(
    start_date: Optional[date] = Query(None, description="First day; default 30 finished days"),
    end_date: Optional[date] = Query(None, description="Last day; default yesterday"),
    db: Session = Depends(get_db),
    auth_ctx: TeamAPIKey | TeamContext = Depends(verify_team_api_key_or_session),
) -> Any:
    yesterday = datetime.now(timezone.utc).date() - timedelta(days=1)
    end = min(end_date or yesterday, yesterday)  # today's bill has not arrived
    start = start_date or end - timedelta(days=29)
    if start > end:
        raise HTTPException(status_code=422, detail="Choose a period with at least one finished day.")
    if (end - start).days >= MAX_DAYS:
        raise HTTPException(status_code=422, detail=f"Choose a period of at most {MAX_DAYS} days.")
    report = margin_report(db, get_effective_team_id(auth_ctx), start, end)
    margin = report.revenue_usd - report.cost_usd
    return MarginReportOut(
        start_date=start,
        end_date=end,
        revenue_usd=round(report.revenue_usd, 2),
        cost_usd=round(report.cost_usd, 2),
        margin_usd=round(margin, 2),
        margin_pct=round(margin / report.revenue_usd * 100, 1) if report.revenue_usd else None,
        customers=[_customer(c) for c in report.customers],
        untagged=_customer(report.untagged),
        gpu_spend_usd=round(report.gpu_spend_usd, 2),
        other_gpu_spend_usd=round(max(report.gpu_spend_usd - report.gpu_cost_usd, 0.0), 2),
        days_without_cost=report.days_without_cost,
    )


def _name(value: str) -> str:
    value = value.strip()
    if not value:
        raise PydanticCustomError("name_required", "must not be empty")
    return value


def _not_negative(value: Decimal) -> Decimal:
    if value < 0:
        raise PydanticCustomError("amount_negative", "must not be negative")
    return value


class RevenueIn(BaseModel):
    customer_id: str = Field(..., max_length=200, description="As sent with requests")
    customer_name: Optional[str] = Field(None, max_length=255)
    month: str = Field(..., pattern=r"^20\d{2}-(0[1-9]|1[0-2])$", description="YYYY-MM")
    revenue_usd: Decimal = Field(..., max_digits=14, decimal_places=2)

    _id = field_validator("customer_id")(_name)
    _amount = field_validator("revenue_usd")(_not_negative)


class RevenueBatch(BaseModel):
    rows: List[RevenueIn] = Field(..., min_length=1, max_length=MAX_ROWS)


@router.put("/revenue", summary="Set what customers pay per month (team admins)")
def set_revenue(
    batch: RevenueBatch,
    db: Session = Depends(get_db),
    auth_ctx: TeamAPIKey | TeamContext = Depends(require_team_admin_or_api_key),
) -> Any:
    """Add or replace months. A month's figure also holds for later months, until you send a newer one."""
    team_id = get_effective_team_id(auth_ctx)
    clear_sample_data(db, team_id)
    # The last row for a customer and month wins
    wanted = {(row.customer_id, date.fromisoformat(f"{row.month}-01")): row for row in batch.rows}
    ids = {customer_id for customer_id, _ in wanted}
    stored = db.query(CustomerRevenue).filter(CustomerRevenue.team_id == team_id, CustomerRevenue.customer_id.in_(ids))
    existing = {(entry.customer_id, entry.month): entry for entry in stored}
    for key, row in wanted.items():
        entry = existing.get(key)
        if entry is None:
            entry = CustomerRevenue(team_id=team_id, customer_id=key[0], month=key[1])
            db.add(entry)
        entry.revenue_usd = row.revenue_usd
        entry.customer_name = (row.customer_name or "").strip() or entry.customer_name
    db.commit()
    record_change(db, auth_ctx, "customer_revenue_set", {"rows": len(wanted)})
    return {"saved": len(wanted)}


@router.delete("/revenue", status_code=status.HTTP_204_NO_CONTENT, summary="Remove a customer's revenue (team admins)")
def delete_revenue(
    customer_id: str = Query(..., max_length=200),
    db: Session = Depends(get_db),
    auth_ctx: TeamAPIKey | TeamContext = Depends(require_team_admin_or_api_key),
) -> Response:
    team_id = get_effective_team_id(auth_ctx)
    removed = (
        db.query(CustomerRevenue)
        .filter(CustomerRevenue.team_id == team_id, CustomerRevenue.customer_id == customer_id)
        .delete()
    )
    db.commit()
    if removed:
        record_change(db, auth_ctx, "customer_revenue_removed", {"rows": removed})
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class PriceIn(BaseModel):
    model_name: str = Field(..., max_length=255)
    input_usd_per_million: Decimal = Field(..., max_digits=12, decimal_places=6)
    output_usd_per_million: Decimal = Field(..., max_digits=12, decimal_places=6)

    _id = field_validator("model_name")(_name)
    _amounts = field_validator("input_usd_per_million", "output_usd_per_million")(_not_negative)


class PriceOut(BaseModel):
    model_name: str
    input_usd_per_million: float
    output_usd_per_million: float


@router.get("/prices", response_model=List[PriceOut], summary="Token prices of the API models you call")
def list_prices(
    db: Session = Depends(get_db),
    auth_ctx: TeamAPIKey | TeamContext = Depends(verify_team_api_key_or_session),
) -> Any:
    team_id = get_effective_team_id(auth_ctx)
    prices = db.query(ModelPrice).filter(ModelPrice.team_id == team_id).order_by(ModelPrice.model_name)
    return [PriceOut.model_validate(price, from_attributes=True) for price in prices]


@router.put("/prices", response_model=PriceOut, summary="Set a model's token price (team admins)")
def set_price(
    price: PriceIn,
    db: Session = Depends(get_db),
    auth_ctx: TeamAPIKey | TeamContext = Depends(require_team_admin_or_api_key),
) -> Any:
    """Requests to the model cost their tokens times this price, instead of a share of the GPU bill."""
    team_id = get_effective_team_id(auth_ctx)
    clear_sample_data(db, team_id)
    entry = (
        db.query(ModelPrice).filter(ModelPrice.team_id == team_id, ModelPrice.model_name == price.model_name).first()
    )
    if entry is None:
        entry = ModelPrice(team_id=team_id, model_name=price.model_name)
        db.add(entry)
    entry.input_usd_per_million = price.input_usd_per_million
    entry.output_usd_per_million = price.output_usd_per_million
    db.commit()
    record_change(db, auth_ctx, "model_price_set", {"model": price.model_name})
    return PriceOut.model_validate(entry, from_attributes=True)


@router.delete("/prices", status_code=status.HTTP_204_NO_CONTENT, summary="Remove a model's price (team admins)")
def delete_price(
    model_name: str = Query(..., max_length=255),
    db: Session = Depends(get_db),
    auth_ctx: TeamAPIKey | TeamContext = Depends(require_team_admin_or_api_key),
) -> Response:
    team_id = get_effective_team_id(auth_ctx)
    removed = db.query(ModelPrice).filter(ModelPrice.team_id == team_id, ModelPrice.model_name == model_name).delete()
    db.commit()
    if removed:
        record_change(db, auth_ctx, "model_price_removed", {"model": model_name})
    return Response(status_code=status.HTTP_204_NO_CONTENT)
