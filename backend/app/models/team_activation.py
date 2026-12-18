"""When a team first reached each activation step (HLX-078)."""

from datetime import datetime
from typing import Optional
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

# Step name -> column. Each column is written once, the first time the step happens, and never again.
STEPS = {
    "signed_up": "signed_up_at",
    "first_api_key": "first_api_key_at",
    "first_data": "first_data_at",
    "first_dashboard_view": "first_dashboard_view_at",
    "first_alert": "first_alert_at",
}


class TeamActivation(Base):
    """One row per team."""

    __tablename__ = "team_activation"

    team_id: Mapped[UUID] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), primary_key=True)
    signed_up_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    first_api_key_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    first_data_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    first_dashboard_view_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    first_alert_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
