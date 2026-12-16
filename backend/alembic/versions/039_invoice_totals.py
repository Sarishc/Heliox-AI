"""Add invoice_totals for bill reconciliation (HLX-084).

One row per team, provider and month: what the provider actually billed, entered by the team.
Heliox compares its own monthly total against it and flags differences over 1%.

Additive only: creates one table and touches no existing rows. Downgrade drops the table (and the
invoice totals entered into it).

Revision ID: 039
Revises: 038
Create Date: 2026-12-13
"""

import sqlalchemy as sa
from alembic import op

revision = "039"
down_revision = "038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "invoice_totals",
        sa.Column("id", sa.Uuid(), primary_key=True, comment="Unique identifier for the record"),
        sa.Column("team_id", sa.Uuid(), sa.ForeignKey("teams.id", ondelete="CASCADE"), nullable=False),
        sa.Column("provider", sa.String(100), nullable=False, comment="Lower-cased provider, e.g. aws"),
        sa.Column("month", sa.Date(), nullable=False, comment="First day of the billed month"),
        sa.Column("amount_usd", sa.Numeric(14, 2), nullable=False),
        sa.Column("source", sa.String(16), nullable=False, server_default="manual"),
        sa.Column("note", sa.String(500), nullable=True),
        sa.Column("entered_by_user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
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
        sa.UniqueConstraint("team_id", "provider", "month", name="uq_invoice_totals_team_provider_month"),
        sa.CheckConstraint("amount_usd >= 0", name="ck_invoice_totals_amount_nonnegative"),
        # EXTRACT on a date has no time-zone dependency (date_trunc would go through timestamptz)
        sa.CheckConstraint("EXTRACT(day FROM month) = 1", name="ck_invoice_totals_month_is_first_day"),
    )
    op.create_index("ix_invoice_totals_team_id", "invoice_totals", ["team_id"])


def downgrade() -> None:
    op.drop_index("ix_invoice_totals_team_id", table_name="invoice_totals")
    op.drop_table("invoice_totals")
