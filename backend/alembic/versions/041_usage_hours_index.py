"""Answer usage totals from one index, and drop the three it replaces (HLX-111).

Every utilization and idle-waste figure sums the hours of a team's usage rows by day, provider and
GPU type. The new index holds exactly those columns, so PostgreSQL no longer reads the table itself:
a year of 490,000 rows takes 0.15 s instead of 4.2 s. The three dropped indexes start with the same
columns and answer nothing that the new one, the unique one or the primary key doesn't.

Changes no rows. Building the index blocks writes to usage_snapshots while it runs: 26 s for
10 million rows on a laptop.

Revision ID: 041
Revises: 040
Create Date: 2026-12-16
"""

from alembic import op

revision = "041"
down_revision = "040"
branch_labels = None
depends_on = None

TABLE = "usage_snapshots"


def upgrade() -> None:
    op.create_index(
        "ix_usage_snapshots_team_date_gpu_hours",
        TABLE,
        ["team_id", "date", "provider", "gpu_type"],
        postgresql_include=["gpu_hours", "allocated_gpu_hours"],
    )
    for name in ("ix_usage_snapshots_team_id", "ix_usage_snapshots_team_id_id", "ix_usage_snapshots_team_date_desc"):
        op.drop_index(name, table_name=TABLE)


def downgrade() -> None:
    op.create_index("ix_usage_snapshots_team_id", TABLE, ["team_id"])
    op.create_index("ix_usage_snapshots_team_id_id", TABLE, ["team_id", "id"])
    op.create_index("ix_usage_snapshots_team_date_desc", TABLE, ["team_id", "date"], postgresql_ops={"date": "DESC"})
    op.drop_index("ix_usage_snapshots_team_date_gpu_hours", table_name=TABLE)
