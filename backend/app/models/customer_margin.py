"""What a team's own customers pay, and what the API models it calls cost."""

from datetime import date
from decimal import Decimal
from typing import Optional
from uuid import UUID

from sqlalchemy import Boolean, Date, ForeignKey, Numeric, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDMixin


class ModelPrice(Base, UUIDMixin, TimestampMixin):
    """The team's own token price for a model it calls through an API. Entered by the team, never guessed."""

    __tablename__ = "model_prices"
    __table_args__ = (UniqueConstraint("team_id", "model_name", name="uq_model_prices_team_model"),)

    team_id: Mapped[UUID] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), nullable=False)
    model_name: Mapped[str] = mapped_column(String(255), nullable=False)
    input_usd_per_million: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False)
    output_usd_per_million: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False)
    is_sample: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))


class CustomerRevenue(Base, UUIDMixin, TimestampMixin):
    """What one customer pays the team in one month. It holds until a later month says otherwise."""

    __tablename__ = "customer_revenues"
    __table_args__ = (
        UniqueConstraint("team_id", "customer_id", "month", name="uq_customer_revenues_team_customer_month"),
    )

    team_id: Mapped[UUID] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), nullable=False)
    customer_id: Mapped[str] = mapped_column(String(200), nullable=False)
    customer_name: Mapped[Optional[str]] = mapped_column(String(255))
    month: Mapped[date] = mapped_column(Date, nullable=False)  # its first day
    revenue_usd: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    is_sample: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
