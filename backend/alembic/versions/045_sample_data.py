"""Sample data a new team can load and remove (HLX-076).

Sample rows are tagged, so removing them can never touch a real row, and the team records that it
is looking at sample data. Existing rows are real: the constant default needs no table rewrite.

Revision ID: 045
Revises: 044
Create Date: 2026-12-21
"""

import sqlalchemy as sa
from alembic import op

revision = "045"
down_revision = "044"
branch_labels = None
depends_on = None

TABLES = ("cost_snapshots", "usage_snapshots", "jobs")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("is_sample", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column(
        "teams",
        sa.Column(
            "sample_data_loaded_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="When sample data was loaded; null when the team has none",
        ),
    )


def downgrade() -> None:
    # Without the tag, sample rows would pass for real spend
    for table in TABLES:
        op.execute(f"DELETE FROM {table} WHERE is_sample")
    op.drop_column("teams", "sample_data_loaded_at")
    for table in reversed(TABLES):
        op.drop_column(table, "is_sample")
