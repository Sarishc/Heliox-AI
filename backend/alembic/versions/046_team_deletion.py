"""Teams can be deleted with 30 days to undo (HLX-108).

Revision ID: 046
Revises: 045
"""

import sqlalchemy as sa

from alembic import op

revision = "046"
down_revision = "045"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "teams",
        sa.Column(
            "deleted_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="When the owner deleted the team; erased for good 30 days later",
        ),
    )
    # Every request asks which teams are deleted; almost none are
    op.create_index("ix_teams_deleted", "teams", ["id"], postgresql_where=sa.text("deleted_at IS NOT NULL"))


def downgrade() -> None:
    # Without the column a deleted team would be back in use, so refuse instead of reviving it
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM teams WHERE deleted_at IS NOT NULL")):
        raise RuntimeError("Some teams are deleted but not erased yet: restore or erase them before downgrading")
    op.drop_index("ix_teams_deleted", table_name="teams")
    op.drop_column("teams", "deleted_at")
