"""A cloud invoice total, per team, provider and month, for bill reconciliation (HLX-084)."""

from datetime import date
from decimal import Decimal
from typing import Optional
from uuid import UUID

from sqlalchemy import Date, ForeignKey, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDMixin


class InvoiceTotal(Base, UUIDMixin, TimestampMixin):
    """What the provider billed for a month, entered by the team (or imported later)."""

    __tablename__ = "invoice_totals"

    team_id: Mapped[UUID] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(100), nullable=False, comment="Lower-cased provider, e.g. aws")
    month: Mapped[date] = mapped_column(Date, nullable=False, comment="First day of the billed month")
    amount_usd: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="manual", server_default="manual")
    note: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    entered_by_user_id: Mapped[Optional[UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (UniqueConstraint("team_id", "provider", "month", name="uq_invoice_totals_team_provider_month"),)
