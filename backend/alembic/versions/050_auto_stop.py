"""Stop idle GPU workloads after approval.

Revision ID: 050
Revises: 049
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "050"
down_revision = "049"
branch_labels = None
depends_on = None

IS_OPEN = "status IN ('pending','approved','stopping','stopped','start_approved','starting')"


def _table(name: str, *columns, sample: bool = True) -> None:
    uuid = postgresql.UUID(as_uuid=True)
    at = sa.DateTime(timezone=True)
    common = [
        sa.Column("id", uuid, primary_key=True),
        sa.Column("team_id", uuid, sa.ForeignKey("teams.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", at, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", at, nullable=False, server_default=sa.func.now()),
    ]
    if sample:
        common.append(sa.Column("is_sample", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.create_table(name, *common, *columns)


def _identity() -> list:
    return [
        sa.Column("cluster", sa.String(100), nullable=False),
        sa.Column("namespace", sa.String(63), nullable=False),
        sa.Column("kind", sa.String(63), nullable=False),
        sa.Column("name", sa.String(253), nullable=False),
        sa.Column("uid", sa.String(64), nullable=False),
        sa.Column("replicas", sa.Integer(), nullable=False),
        sa.Column("gpus", sa.Integer(), nullable=False),
    ]


def upgrade() -> None:
    at = sa.DateTime(timezone=True)
    _table(
        "auto_stop_settings",
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("idle_minutes", sa.Integer(), nullable=False, server_default=sa.text("60")),
        sa.Column("controller_seen_at", at, nullable=True),
        sa.UniqueConstraint("team_id", name="auto_stop_settings_team_id_key"),
        sample=False,
    )
    _table(
        "gpu_nodes",
        sa.Column("cluster", sa.String(100), nullable=False),
        sa.Column("node", sa.String(253), nullable=False),
        sa.Column("provider", sa.String(100), nullable=False),
        sa.Column("gpu_type", sa.String(100), nullable=False),
        sa.Column("gpu_count", sa.Integer(), nullable=False),
        sa.Column("idle_seconds", sa.Integer(), nullable=True),
        sa.Column("reported_at", at, nullable=False),
        sa.UniqueConstraint("team_id", "cluster", "node", name="uq_gpu_nodes_team_cluster_node"),
        sample=False,
    )
    _table(
        "gpu_workloads",
        *_identity(),
        sa.Column("nodes", sa.JSON(), nullable=False),
        sa.Column("blocked", sa.String(200), nullable=True),
        sa.Column("reported_at", at, nullable=False),
        sa.UniqueConstraint("team_id", "cluster", "namespace", "kind", "name", name="uq_gpu_workloads_identity"),
        sample=False,
    )
    _table(
        "stop_requests",
        *_identity(),
        sa.Column("nodes", sa.JSON(), nullable=False),
        sa.Column("provider", sa.String(100), nullable=False),
        sa.Column("gpu_type", sa.String(100), nullable=False),
        sa.Column("idle_seconds", sa.Integer(), nullable=False),
        sa.Column("hourly_usd", sa.Float(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("note", sa.String(300), nullable=True),
        sa.Column(
            "decided_by_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("changed_at", at, nullable=False),
        sa.Column("stopped_at", at, nullable=True),
        sa.Column("released_at", at, nullable=True),
        sa.Column("started_at", at, nullable=True),
        sa.Column("notified_at", at, nullable=True),
    )
    op.create_index("ix_stop_requests_team_status", "stop_requests", ["team_id", "status"])
    op.create_index(
        "uq_stop_requests_open",
        "stop_requests",
        ["team_id", "cluster", "namespace", "kind", "name"],
        unique=True,
        postgresql_where=sa.text(IS_OPEN),
    )


def downgrade() -> None:
    for table in ("stop_requests", "gpu_workloads", "gpu_nodes", "auto_stop_settings"):
        op.drop_table(table)
