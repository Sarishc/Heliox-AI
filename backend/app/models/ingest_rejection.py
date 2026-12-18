"""A rejected ingestion request, kept so a team can fix its own pipeline (HLX-083)."""

from typing import Optional
from uuid import UUID

from sqlalchemy import JSON, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDMixin


class IngestRejection(Base, UUIDMixin, TimestampMixin):
    """One ingestion request that Heliox refused in whole or in part. Refused values are not stored."""

    __tablename__ = "ingest_rejections"

    team_id: Mapped[UUID] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), nullable=False)
    api_key_id: Mapped[Optional[UUID]] = mapped_column(
        ForeignKey("team_api_keys.id", ondelete="SET NULL"), nullable=True
    )
    key_name: Mapped[str] = mapped_column(String(255), nullable=False)
    endpoint: Mapped[str] = mapped_column(String(100), nullable=False)
    rejected_count: Mapped[int] = mapped_column(Integer, nullable=False)
    reasons: Mapped[list] = mapped_column(JSON, nullable=False, default=list)

    __table_args__ = (Index("ix_ingest_rejections_team_created", "team_id", "created_at"),)
