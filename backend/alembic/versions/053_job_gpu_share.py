"""Jobs that hold part of a GPU.

Revision ID: 053
Revises: 052
"""

import sqlalchemy as sa

from alembic import op

revision = "053"
down_revision = "052"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "jobs",
        sa.Column("gpu_share", sa.Float(), nullable=True, comment="Part of each GPU the job holds; null is all of it"),
    )


def downgrade() -> None:
    op.drop_column("jobs", "gpu_share")
