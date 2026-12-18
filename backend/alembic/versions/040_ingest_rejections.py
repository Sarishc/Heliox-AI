"""Add ingest_rejections: a per-team log of rejected ingestion requests (HLX-083).

One row per ingestion request that a team's own API key sent and Heliox refused (in whole or in
part), with the endpoint, the key, the time, how many records were refused and why. The refused
values themselves are not stored. The service keeps the newest 500 rows per team.

Additive only: creates one table and touches no existing rows. Downgrade drops the table (and the
log in it).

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
        "ingest_rejections",
        sa.Column("id", sa.Uuid(), primary_key=True, comment="Unique identifier for the record"),
        sa.Column("team_id", sa.Uuid(), sa.ForeignKey("teams.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "api_key_id",
            sa.Uuid(),
            sa.ForeignKey("team_api_keys.id", ondelete="SET NULL"),
            nullable=True,
            comment="Key that sent the request (null once the key is deleted)",
        ),
        sa.Column("key_name", sa.String(255), nullable=False, comment="The key's name when the request arrived"),
        sa.Column("endpoint", sa.String(100), nullable=False, comment="e.g. POST /api/v1/ingest/cost"),
        sa.Column("rejected_count", sa.Integer(), nullable=False, comment="Records refused in this request"),
        sa.Column("reasons", sa.JSON(), nullable=False, comment="Up to 20 {field, message} entries"),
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
        sa.CheckConstraint("rejected_count >= 0", name="ck_ingest_rejections_count_nonnegative"),
    )
    op.create_index("ix_ingest_rejections_team_created", "ingest_rejections", ["team_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_ingest_rejections_team_created", table_name="ingest_rejections")
    op.drop_table("ingest_rejections")
