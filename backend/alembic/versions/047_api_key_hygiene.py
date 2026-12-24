"""Who made an API key, and whether its expiry was announced (HLX-023, HLX-109).

Older keys keep no creator: the activity log doesn't say which key an entry is about.

Revision ID: 047
Revises: 046
"""

import sqlalchemy as sa

from alembic import op

revision = "047"
down_revision = "046"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "team_api_keys",
        sa.Column(
            "created_by_user_id",
            sa.UUID(),
            sa.ForeignKey("users.id", name="fk_team_api_keys_created_by", ondelete="SET NULL"),
            nullable=True,
            comment="Who created or last rotated the key; null for older keys and keys made by the platform",
        ),
    )
    op.add_column(
        "team_api_keys",
        sa.Column("expiry_reminded_at", sa.DateTime(), nullable=True, comment="When the team was told it expires soon"),
    )


def downgrade() -> None:
    op.drop_column("team_api_keys", "expiry_reminded_at")
    op.drop_column("team_api_keys", "created_by_user_id")
