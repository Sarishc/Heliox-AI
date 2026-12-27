"""Stopping idle GPU workloads after a person approves it: what runs where, and each request to stop."""

from datetime import datetime
from typing import Any, List, Optional
from uuid import UUID

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDMixin

# A workload has at most one request in these states
OPEN = ("pending", "approved", "stopping", "stopped", "start_approved", "starting")
_IS_OPEN = text("status IN ('pending','approved','stopping','stopped','start_approved','starting')")


class AutoStopSettings(Base, UUIDMixin, TimestampMixin):
    __tablename__ = "auto_stop_settings"

    team_id: Mapped[UUID] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), nullable=False, unique=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    idle_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=60, server_default=text("60"))
    controller_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class GpuNode(Base, UUIDMixin, TimestampMixin):
    """The latest word from the agent on one GPU machine."""

    __tablename__ = "gpu_nodes"
    __table_args__ = (UniqueConstraint("team_id", "cluster", "node", name="uq_gpu_nodes_team_cluster_node"),)

    team_id: Mapped[UUID] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), nullable=False)
    cluster: Mapped[str] = mapped_column(String(100), nullable=False)
    node: Mapped[str] = mapped_column(String(253), nullable=False)
    provider: Mapped[str] = mapped_column(String(100), nullable=False)
    gpu_type: Mapped[str] = mapped_column(String(100), nullable=False)
    gpu_count: Mapped[int] = mapped_column(Integer, nullable=False)
    # How long every GPU has been idle; null when the agent can't tell, which never counts as idle
    idle_seconds: Mapped[Optional[int]] = mapped_column(Integer)
    reported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class GpuWorkload(Base, UUIDMixin, TimestampMixin):
    """A Kubernetes workload that holds GPUs, as last seen by the controller in the cluster."""

    __tablename__ = "gpu_workloads"
    __table_args__ = (
        UniqueConstraint("team_id", "cluster", "namespace", "kind", "name", name="uq_gpu_workloads_identity"),
    )

    team_id: Mapped[UUID] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), nullable=False)
    cluster: Mapped[str] = mapped_column(String(100), nullable=False)
    namespace: Mapped[str] = mapped_column(String(63), nullable=False)
    kind: Mapped[str] = mapped_column(String(63), nullable=False)
    name: Mapped[str] = mapped_column(String(253), nullable=False)
    uid: Mapped[str] = mapped_column(String(64), nullable=False)
    replicas: Mapped[int] = mapped_column(Integer, nullable=False)
    gpus: Mapped[int] = mapped_column(Integer, nullable=False)
    nodes: Mapped[List[Any]] = mapped_column(JSON, nullable=False)
    blocked: Mapped[Optional[str]] = mapped_column(String(200))  # why it can't be stopped
    reported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class StopRequest(Base, UUIDMixin, TimestampMixin):
    """One request to stop an idle workload.

    pending -> approved -> stopping -> stopped -> start_approved -> starting -> started
    pending -> declined | expired;  approved | stopping -> expired | failed;  stopped -> closed after 30 days
    """

    __tablename__ = "stop_requests"
    __table_args__ = (
        Index("ix_stop_requests_team_status", "team_id", "status"),
        Index(
            "uq_stop_requests_open",
            "team_id",
            "cluster",
            "namespace",
            "kind",
            "name",
            unique=True,
            postgresql_where=_IS_OPEN,
            sqlite_where=_IS_OPEN,
        ),
    )

    team_id: Mapped[UUID] = mapped_column(ForeignKey("teams.id", ondelete="CASCADE"), nullable=False)
    cluster: Mapped[str] = mapped_column(String(100), nullable=False)
    namespace: Mapped[str] = mapped_column(String(63), nullable=False)
    kind: Mapped[str] = mapped_column(String(63), nullable=False)
    name: Mapped[str] = mapped_column(String(253), nullable=False)
    uid: Mapped[str] = mapped_column(String(64), nullable=False)
    replicas: Mapped[int] = mapped_column(Integer, nullable=False)  # to go back to
    gpus: Mapped[int] = mapped_column(Integer, nullable=False)
    nodes: Mapped[List[Any]] = mapped_column(JSON, nullable=False)  # the machines it ran on
    provider: Mapped[str] = mapped_column(String(100), nullable=False)
    gpu_type: Mapped[str] = mapped_column(String(100), nullable=False)
    idle_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    hourly_usd: Mapped[Optional[float]] = mapped_column(Float)  # null: no price known for these GPUs
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    note: Mapped[Optional[str]] = mapped_column(String(300))  # why it ended the way it did
    decided_by_user_id: Mapped[Optional[UUID]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    stopped_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    released_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))  # the machines are gone
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    notified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    is_sample: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
