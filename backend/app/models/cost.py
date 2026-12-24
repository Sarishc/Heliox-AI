"""Cost and usage snapshot models for Heliox-AI."""

from datetime import date, datetime
from decimal import Decimal
from typing import Optional
from uuid import UUID

from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Numeric, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDMixin


class CostSnapshot(Base, UUIDMixin, TimestampMixin):
    """
    Cost snapshot model for tracking daily GPU costs.

    Stores daily cost information per provider and GPU type
    for cost analysis and reporting.
    """

    __tablename__ = "cost_snapshots"

    # Date and Provider Info
    team_id: Mapped[UUID] = mapped_column(
        ForeignKey("teams.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="Reference to the team that owns this cost snapshot",
    )
    date: Mapped[date] = mapped_column(Date, nullable=False, comment="Date of the cost snapshot")

    provider: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        comment="Cloud provider or platform (e.g., AWS, GCP, Azure)",
    )

    gpu_type: Mapped[str] = mapped_column(String(100), nullable=False, comment="Type of GPU (e.g., A100, H100, V100)")

    # Cost Data
    cost_usd: Mapped[Decimal] = mapped_column(
        Numeric(precision=12, scale=2),
        nullable=False,
        comment="Cost in USD for this snapshot",
    )

    # Cost ledger (migration 038). 'legacy' rows are totals of unknown provenance and only change
    # through an approved reconciliation; 'ledger' rows are derived from cost_source_records.
    # The gate constraint keeps every row legacy until the ledger is approved for live use.
    source_mode: Mapped[str] = mapped_column(String(8), nullable=False, default="legacy", server_default="legacy")
    completeness: Mapped[str] = mapped_column(String(12), nullable=False, default="legacy", server_default="legacy")
    unconverted_count: Mapped[int] = mapped_column(nullable=False, default=0, server_default=text("0"))
    ledger_updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    # HLX-076: the made-up month a team can load before it has data; never next to real rows
    is_sample: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))

    # Composite index and unique constraint for efficient querying and upserts
    __table_args__ = (
        Index(
            "ix_cost_snapshots_team_date_provider_gpu",
            "team_id",
            "date",
            "provider",
            "gpu_type",
            unique=True,  # Unique constraint for idempotent upserts
        ),
        Index("ix_cost_snapshots_date", "date"),
        CheckConstraint("source_mode IN ('legacy','ledger')", name="ck_cost_snapshots_source_mode"),
        CheckConstraint(
            "(source_mode = 'legacy' AND completeness = 'legacy' AND unconverted_count = 0 AND ledger_updated_at IS NULL)\n"
            "    OR (source_mode = 'ledger' AND completeness IN ('complete','estimated','incomplete') "
            "AND ledger_updated_at IS NOT NULL\n"
            "        AND unconverted_count >= 0 AND (unconverted_count = 0 OR completeness = 'incomplete'))",
            name="ck_cost_snapshots_completeness",
        ),
        CheckConstraint("source_mode = 'legacy'", name="ck_cost_snapshots_gate_legacy_only"),
    )

    def __repr__(self) -> str:
        return (
            f"<CostSnapshot(date={self.date}, provider={self.provider}, "
            f"gpu={self.gpu_type}, cost=${self.cost_usd})>"
        )


class UsageSnapshot(Base, UUIDMixin, TimestampMixin):
    """
    Usage snapshot model for tracking daily GPU usage hours.

    Stores daily usage information per provider and GPU type
    for usage analysis and capacity planning.
    """

    __tablename__ = "usage_snapshots"

    # Date and Provider Info
    team_id: Mapped[UUID] = mapped_column(
        ForeignKey("teams.id", ondelete="CASCADE"),
        nullable=False,
        comment="Reference to the team that owns this usage snapshot",
    )
    date: Mapped[date] = mapped_column(Date, nullable=False, comment="Date of the usage snapshot")

    provider: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        comment="Cloud provider or platform (e.g., AWS, GCP, Azure)",
    )

    gpu_type: Mapped[str] = mapped_column(String(100), nullable=False, comment="Type of GPU (e.g., A100, H100, V100)")

    environment: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        default="unknown",
        comment="Environment tag (e.g., prod, staging, dev)",
    )

    project: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
        default="unknown",
        comment="Project or cost center tag",
    )

    # Usage Data
    # 6 decimals: the agent reports every ~60s, so a single report is often < 0.01 h
    gpu_hours: Mapped[Decimal] = mapped_column(
        Numeric(precision=14, scale=6),
        nullable=False,
        comment="Busy GPU-hours (utilization x time)",
    )

    # GPUs present and powered x time, as seen by the agent. This is the paid
    # capacity that idle waste is measured against; 0 means not measured.
    allocated_gpu_hours: Mapped[Decimal] = mapped_column(
        Numeric(precision=14, scale=6),
        nullable=False,
        default=0,
        server_default="0",
        comment="Allocated (powered-on) GPU-hours reported by the agent",
    )

    # HLX-076: the made-up month a team can load before it has data; never next to real rows
    is_sample: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))

    # Composite index for efficient querying
    __table_args__ = (
        Index(
            "ix_usage_snapshots_team_date_provider_gpu_env_project",
            "team_id",
            "date",
            "provider",
            "gpu_type",
            "environment",
            "project",
            unique=True,
        ),
        Index("ix_usage_snapshots_date", "date"),
        # Holds the hours too, so a team's totals are read from the index alone
        Index(
            "ix_usage_snapshots_team_date_gpu_hours",
            "team_id",
            "date",
            "provider",
            "gpu_type",
            postgresql_include=["gpu_hours", "allocated_gpu_hours"],
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<UsageSnapshot(date={self.date}, provider={self.provider}, "
            f"gpu={self.gpu_type}, hours={self.gpu_hours})>"
        )
