"""Which customer each AI request served, what API models cost, and what customers pay.

Revision ID: 049
Revises: 048
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "049"
down_revision = "048"
branch_labels = None
depends_on = None


def _owned_columns() -> list:
    return [
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "team_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("teams.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("is_sample", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    ]


def upgrade() -> None:
    op.add_column("inference_spans", sa.Column("customer_id", sa.String(200), nullable=True))
    op.add_column("inference_spans", sa.Column("api_cost_usd", sa.Float(), nullable=True))
    op.add_column(
        "inference_spans", sa.Column("request_count", sa.Integer(), nullable=False, server_default=sa.text("1"))
    )
    op.add_column(
        "inference_spans", sa.Column("is_sample", sa.Boolean(), nullable=False, server_default=sa.text("false"))
    )
    op.create_table(
        "model_prices",
        *_owned_columns(),
        sa.Column("model_name", sa.String(255), nullable=False),
        sa.Column("input_usd_per_million", sa.Numeric(12, 6), nullable=False),
        sa.Column("output_usd_per_million", sa.Numeric(12, 6), nullable=False),
        sa.UniqueConstraint("team_id", "model_name", name="uq_model_prices_team_model"),
    )
    op.create_table(
        "customer_revenues",
        *_owned_columns(),
        sa.Column("customer_id", sa.String(200), nullable=False),
        sa.Column("customer_name", sa.String(255), nullable=True),
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("revenue_usd", sa.Numeric(14, 2), nullable=False),
        sa.UniqueConstraint("team_id", "customer_id", "month", name="uq_customer_revenues_team_customer_month"),
    )


def downgrade() -> None:
    op.drop_table("customer_revenues")
    op.drop_table("model_prices")
    # Without the tag, sample rows would pass for real requests
    op.execute("DELETE FROM inference_spans WHERE is_sample")
    for column in ("is_sample", "request_count", "api_cost_usd", "customer_id"):
        op.drop_column("inference_spans", column)
