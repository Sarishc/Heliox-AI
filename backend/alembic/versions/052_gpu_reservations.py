"""Track GPUs that are paid for in advance.

Revision ID: 052
Revises: 051
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "052"
down_revision = "051"
branch_labels = None
depends_on = None


def _common() -> list:
    uuid, at = postgresql.UUID(as_uuid=True), sa.DateTime(timezone=True)
    return [
        sa.Column("id", uuid, primary_key=True),
        sa.Column("team_id", uuid, sa.ForeignKey("teams.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", at, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", at, nullable=False, server_default=sa.func.now()),
    ]


def upgrade() -> None:
    op.create_table(
        "gpu_reservations",
        *_common(),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("provider", sa.String(100), nullable=False),
        sa.Column("gpu_type", sa.String(100), nullable=False),
        sa.Column("external_id", sa.String(500), nullable=True),
        sa.Column("gpu_count", sa.Integer(), nullable=True),
        sa.Column("usd_per_gpu_hour", sa.Numeric(12, 6), nullable=True),
        sa.Column("starts_on", sa.Date(), nullable=True),
        sa.Column("ends_on", sa.Date(), nullable=True),
        sa.Column("unused_alerted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ending_alerted_for", sa.Date(), nullable=True),
        sa.Column("is_sample", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.UniqueConstraint("team_id", "provider", "external_id", name="uq_gpu_reservations_team_provider_external"),
    )
    op.create_index("ix_gpu_reservations_team_id", "gpu_reservations", ["team_id"])
    op.create_table(
        "reservation_days",
        *_common(),
        sa.Column(
            "reservation_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("gpu_reservations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("used_usd", sa.Numeric(12, 2), nullable=False),
        sa.Column("unused_usd", sa.Numeric(12, 2), nullable=False),
        sa.UniqueConstraint("reservation_id", "date", name="uq_reservation_days_reservation_date"),
    )
    op.create_index("ix_reservation_days_team_id", "reservation_days", ["team_id"])


def downgrade() -> None:
    op.drop_table("reservation_days")
    op.drop_table("gpu_reservations")
