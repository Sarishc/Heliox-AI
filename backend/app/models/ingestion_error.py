"""A rejected ingest request, kept so a team can fix its own pipeline (HLX-083)."""

from typing import Optional
from uuid import UUID

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDMixin


class IngestionError(Base, UUIDMixin, TimestampMixin):
    __tablename__ = "ingestion_errors"

    team_id: Mapped[UUID] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), nullable=False, index=True)
    api_key_id: Mapped[Optional[UUID]] = mapped_column(
        ForeignKey("team_api_keys.id", ondelete="SET NULL"), nullable=True
    )
    key_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, comment="Name of the key used")
    endpoint: Mapped[str] = mapped_column(String(32), nullable=False, comment="usage or cost")
    reason: Mapped[str] = mapped_column(String(1000), nullable=False, comment="Field paths and messages, no values")
