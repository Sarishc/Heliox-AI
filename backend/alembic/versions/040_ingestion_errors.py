"""Add ingestion_errors, the per-team log of rejected ingest requests (HLX-083).

Additive only: creates one table and touches no existing rows. Downgrade drops it.

Revision ID: 040
Revises: 039
Create Date: 2026-12-13
"""

import sqlalchemy as sa
from alembic import op

revision = "040"
down_revision = "039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ingestion_errors",
        sa.Column("id", sa.Uuid(), primary_key=True, comment="Unique identifier for the record"),
        sa.Column("team_id", sa.Uuid(), sa.ForeignKey("teams.id", ondelete="CASCADE"), nullable=False),
        sa.Column("api_key_id", sa.Uuid(), sa.ForeignKey("team_api_keys.id", ondelete="SET NULL"), nullable=True),
        sa.Column("key_name", sa.String(255), nullable=True, comment="Name of the key used"),
        sa.Column("endpoint", sa.String(32), nullable=False, comment="usage or cost"),
        sa.Column("reason", sa.String(1000), nullable=False, comment="Field paths and messages, no values"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
            comment="Timestamp when the record was created",
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
            comment="Timestamp when the record was last updated",
        ),
    )
    op.create_index("ix_ingestion_errors_team_id", "ingestion_errors", ["team_id"])


def downgrade() -> None:
    op.drop_index("ix_ingestion_errors_team_id", table_name="ingestion_errors")
    op.drop_table("ingestion_errors")
