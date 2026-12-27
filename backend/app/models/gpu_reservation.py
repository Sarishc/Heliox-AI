"""GPUs that are paid for in advance, and what of them was used."""

from datetime import date, datetime
from decimal import Decimal
from typing import Optional
from uuid import UUID

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, Numeric, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDMixin


class GpuReservation(Base, UUIDMixin, TimestampMixin):
    """Entered by the team (size, price and dates known), or found in a cloud bill (`external_id` set)."""

    __tablename__ = "gpu_reservations"
    __table_args__ = (
        UniqueConstraint("team_id", "provider", "external_id", name="uq_gpu_reservations_team_provider_external"),
    )

    team_id: Mapped[UUID] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    provider: Mapped[str] = mapped_column(String(100), nullable=False)
    gpu_type: Mapped[str] = mapped_column(String(100), nullable=False)
    external_id: Mapped[Optional[str]] = mapped_column(String(500))
    gpu_count: Mapped[Optional[int]] = mapped_column(Integer)
    usd_per_gpu_hour: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 6))
    starts_on: Mapped[Optional[date]] = mapped_column(Date)
    ends_on: Mapped[Optional[date]] = mapped_column(Date)  # the last day it covers
    unused_alerted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    ending_alerted_for: Mapped[Optional[date]] = mapped_column(Date)
    is_sample: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))


class ReservationDay(Base, UUIDMixin, TimestampMixin):
    """What a cloud bill says about one day of a reservation."""

    __tablename__ = "reservation_days"
    __table_args__ = (UniqueConstraint("reservation_id", "date", name="uq_reservation_days_reservation_date"),)

    team_id: Mapped[UUID] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), nullable=False, index=True)
    reservation_id: Mapped[UUID] = mapped_column(ForeignKey("gpu_reservations.id", ondelete="CASCADE"), nullable=False)
    date: Mapped[date] = mapped_column(Date, nullable=False)
    used_usd: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    unused_usd: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
