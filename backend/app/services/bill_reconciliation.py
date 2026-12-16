"""Bill reconciliation (HLX-084): Heliox's monthly total per provider against the invoice.

difference = Heliox total - invoice total; difference_pct = difference / invoice x 100.
A month is flagged when |difference_pct|, rounded to the 2 decimals shown, is over TOLERANCE_PCT
(so "1.00%" is never flagged), or when the invoice shows spend Heliox never saw. Providers are
compared lower-cased; all GPU types of a provider are summed. Heliox's total is GPU/inference cost
(CostSnapshot); an invoice that also covers storage or egress will differ by that amount.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Dict, List, Literal, Optional, Tuple
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.cost import CostSnapshot
from app.models.invoice_total import InvoiceTotal

TOLERANCE_PCT = Decimal("1.0")


def month_start(d: date) -> date:
    return d.replace(day=1)


def add_months(d: date, n: int) -> date:
    total = d.year * 12 + (d.month - 1) + n
    return date(total // 12, total % 12 + 1, 1)


def normalize_provider(provider: str) -> str:
    return (provider or "").strip().lower()


class ReconciliationRow(BaseModel):
    provider: str
    month: date
    heliox_total_usd: float
    invoice_total_usd: Optional[float] = None
    difference_usd: Optional[float] = None
    difference_pct: Optional[float] = None
    flagged: bool = False
    status: Literal["matched", "mismatch", "no_invoice"]
    note: Optional[str] = None


class ReconciliationResponse(BaseModel):
    tolerance_pct: float = float(TOLERANCE_PCT)
    flagged_count: int = 0
    rows: List[ReconciliationRow] = []


def _row(provider: str, month: date, heliox: Decimal, invoice: Optional[InvoiceTotal]) -> ReconciliationRow:
    heliox_total = float(round(heliox, 2))
    if invoice is None:
        return ReconciliationRow(provider=provider, month=month, heliox_total_usd=heliox_total, status="no_invoice")
    billed = Decimal(invoice.amount_usd)
    difference = heliox - billed
    if billed > 0:
        shown_pct = round(difference / billed * 100, 2)
        pct: Optional[float] = float(shown_pct)
        flagged = abs(shown_pct) > TOLERANCE_PCT  # judged on the figure the user sees
    else:
        pct = None  # a $0 bill: any Heliox spend is a mismatch, but there is no percentage
        flagged = difference != 0
    return ReconciliationRow(
        provider=provider,
        month=month,
        heliox_total_usd=heliox_total,
        invoice_total_usd=float(billed),
        difference_usd=float(round(difference, 2)),
        difference_pct=pct,
        flagged=flagged,
        status="mismatch" if flagged else "matched",
        note=invoice.note,
    )


def reconcile(db: Session, team_id: UUID, first_month: date, last_month: date) -> ReconciliationResponse:
    """Rows for every provider/month in [first_month, last_month] with Heliox spend or an invoice."""
    start, end = month_start(first_month), add_months(month_start(last_month), 1)

    # Summed in Python in exact Decimal: one row per day x provider x GPU type is small per team.
    totals: Dict[Tuple[str, date], Decimal] = {}
    stmt = select(CostSnapshot.provider, CostSnapshot.date, CostSnapshot.cost_usd).where(
        CostSnapshot.team_id == team_id, CostSnapshot.date >= start, CostSnapshot.date < end
    )
    for provider, day, cost in db.execute(stmt).all():
        key = (normalize_provider(provider), month_start(day))
        totals[key] = totals.get(key, Decimal(0)) + Decimal(str(cost or 0))

    invoices = {
        (inv.provider, inv.month): inv
        for inv in db.query(InvoiceTotal)
        .filter(InvoiceTotal.team_id == team_id, InvoiceTotal.month >= start, InvoiceTotal.month < end)
        .all()
    }

    rows = [
        _row(provider, month, totals.get((provider, month), Decimal(0)), invoices.get((provider, month)))
        for provider, month in sorted(set(totals) | set(invoices), key=lambda k: (-k[1].toordinal(), k[0]))
    ]
    return ReconciliationResponse(rows=rows, flagged_count=sum(r.flagged for r in rows))


def get_invoice(db: Session, team_id: UUID, provider: str, month: date) -> Optional[InvoiceTotal]:
    return (
        db.query(InvoiceTotal)
        .filter(
            InvoiceTotal.team_id == team_id,
            InvoiceTotal.provider == normalize_provider(provider),
            InvoiceTotal.month == month_start(month),
        )
        .first()
    )


def set_invoice(
    db: Session,
    team_id: UUID,
    provider: str,
    month: date,
    amount_usd: Decimal,
    note: Optional[str] = None,
    user_id: Optional[UUID] = None,
) -> InvoiceTotal:
    """Create or replace the invoice total for a provider and month."""
    provider, month = normalize_provider(provider), month_start(month)
    if not provider:
        raise ValueError("provider is required")
    if amount_usd < 0:
        raise ValueError("amount_usd must not be negative")
    row = (
        db.query(InvoiceTotal)
        .filter(InvoiceTotal.team_id == team_id, InvoiceTotal.provider == provider, InvoiceTotal.month == month)
        .first()
    )
    if row is None:
        row = InvoiceTotal(team_id=team_id, provider=provider, month=month, amount_usd=amount_usd)
        db.add(row)
    row.amount_usd = amount_usd
    row.note = note
    row.source = "manual"
    row.entered_by_user_id = user_id
    db.commit()
    db.refresh(row)
    return row


def delete_invoice(db: Session, team_id: UUID, provider: str, month: date) -> bool:
    deleted = (
        db.query(InvoiceTotal)
        .filter(
            InvoiceTotal.team_id == team_id,
            InvoiceTotal.provider == normalize_provider(provider),
            InvoiceTotal.month == month_start(month),
        )
        .delete()
    )
    db.commit()
    return bool(deleted)
