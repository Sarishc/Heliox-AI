"""Bill reconciliation (HLX-084): Heliox's monthly totals against the provider's invoice."""

import re
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Optional, Union

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field, field_validator
from pydantic_core import PydanticCustomError
from sqlalchemy.orm import Session

from app.auth.deps import get_current_user_optional
from app.auth.rbac import get_team_id_from_context, require_team_admin_or_api_key
from app.auth.team_resolution import TeamContext, verify_team_api_key_or_session
from app.core.audit import record_audit_event
from app.core.db import get_db
from app.models.team_api_key import TeamAPIKey
from app.services.bill_reconciliation import (
    ReconciliationResponse,
    add_months,
    delete_invoice,
    get_invoice,
    normalize_provider,
    reconcile,
    set_invoice,
)

router = APIRouter()


def _audit(db: Session, auth_ctx: Any, current_user: Any, action: str, metadata: dict) -> None:
    """Invoice totals decide whether a month is flagged, so every change is recorded."""
    if isinstance(auth_ctx, TeamAPIKey):
        actor_type, actor_id = "api_key", str(auth_ctx.id)
    else:
        actor_type, actor_id = "user", str(current_user.id) if current_user else None
    record_audit_event(
        db,
        team_id=get_team_id_from_context(auth_ctx),
        actor_type=actor_type,
        actor_id=actor_id,
        action=action,
        metadata=metadata,
    )


_MONTH = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")


def _parse_month(value: str) -> date:
    match = _MONTH.match(value or "")
    if not match:
        raise ValueError("month must be YYYY-MM")
    return date(int(match.group(1)), int(match.group(2)), 1)


class InvoiceIn(BaseModel):
    provider: str = Field(..., max_length=100, description="Cloud provider, e.g. aws")
    month: str = Field(..., description="Billed month, YYYY-MM")
    amount_usd: Decimal = Field(..., max_digits=14, decimal_places=2)
    note: Optional[str] = Field(None, max_length=500)

    @field_validator("provider")
    @classmethod
    def _provider(cls, v: str) -> str:
        v = normalize_provider(v)
        if not v:
            # PydanticCustomError, not ValueError: the error must serialize into a clean 422
            raise PydanticCustomError("provider_required", "provider is required")
        return v

    @field_validator("amount_usd")
    @classmethod
    def _amount(cls, v: Decimal) -> Decimal:
        # Checked here, not with Field(ge=0): a Decimal in the error context can't be serialized
        if v < 0:
            raise PydanticCustomError("amount_negative", "amount_usd must not be negative")
        return v

    @field_validator("month")
    @classmethod
    def _month(cls, v: str) -> str:
        try:
            _parse_month(v)
        except ValueError:
            raise PydanticCustomError("month_format", "month must be YYYY-MM") from None
        return v


class InvoiceOut(BaseModel):
    provider: str
    month: date
    amount_usd: float
    note: Optional[str] = None


@router.get(
    "",
    response_model=ReconciliationResponse,
    summary="Heliox's monthly totals against your invoices",
    description=(
        "Per provider per month: Heliox's total, the invoice total you entered, the difference, "
        "and a flag when they differ by more than 1%. Any team member or API key."
    ),
)
def get_reconciliation(
    months: int = Query(6, ge=1, le=24, description="How many months back, including this one"),
    db: Session = Depends(get_db),
    auth_ctx: Union[TeamAPIKey, TeamContext] = Depends(verify_team_api_key_or_session),
) -> Any:
    this_month = datetime.now(timezone.utc).date().replace(day=1)
    return reconcile(db, get_team_id_from_context(auth_ctx), add_months(this_month, -(months - 1)), this_month)


@router.put(
    "/invoices",
    response_model=InvoiceOut,
    summary="Enter or replace an invoice total",
    description="Record what a provider billed for a month. Requires team admin or API key.",
)
def put_invoice(
    body: InvoiceIn,
    db: Session = Depends(get_db),
    auth_ctx: Union[TeamAPIKey, TeamContext] = Depends(require_team_admin_or_api_key),
    current_user: Any = Depends(get_current_user_optional),
) -> Any:
    team_id, month = get_team_id_from_context(auth_ctx), _parse_month(body.month)
    previous = get_invoice(db, team_id, body.provider, month)
    old_amount = str(previous.amount_usd) if previous else None
    row = set_invoice(
        db,
        team_id,
        body.provider,
        month,
        body.amount_usd,
        note=body.note,
        user_id=current_user.id if current_user else None,
    )
    _audit(
        db,
        auth_ctx,
        current_user,
        "invoice_total_set",
        {
            "provider": row.provider,
            "month": body.month,
            "old_amount_usd": old_amount,
            "new_amount_usd": str(row.amount_usd),
        },
    )
    return InvoiceOut(provider=row.provider, month=row.month, amount_usd=float(row.amount_usd), note=row.note)


@router.delete(
    "/invoices",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove an invoice total",
    description="Requires team admin or API key.",
)
def remove_invoice(
    provider: str = Query(..., max_length=100),
    month: str = Query(..., description="YYYY-MM"),
    db: Session = Depends(get_db),
    auth_ctx: Union[TeamAPIKey, TeamContext] = Depends(require_team_admin_or_api_key),
    current_user: Any = Depends(get_current_user_optional),
) -> Response:
    try:
        parsed = _parse_month(month)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    team_id = get_team_id_from_context(auth_ctx)
    previous = get_invoice(db, team_id, provider, parsed)
    if previous is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No invoice total for that month")
    old_amount, provider = str(previous.amount_usd), previous.provider
    delete_invoice(db, team_id, provider, parsed)
    _audit(
        db,
        auth_ctx,
        current_user,
        "invoice_total_removed",
        {"provider": provider, "month": month, "old_amount_usd": old_amount, "new_amount_usd": None},
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
