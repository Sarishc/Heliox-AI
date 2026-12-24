"""How many GPUs a job runs on (HLX-059). Null: not reported, counted as one.

Revision ID: 048
Revises: 047
"""

import sqlalchemy as sa

from alembic import op

revision = "048"
down_revision = "047"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "jobs",
        sa.Column("gpu_count", sa.Integer(), nullable=True, comment="GPUs the job runs on; null counts as one"),
    )


def downgrade() -> None:
    op.drop_column("jobs", "gpu_count")
