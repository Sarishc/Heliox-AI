"""Each team chooses when its weekly report is sent (HLX-094).

Adds the day and hour (UTC), an on/off switch and when the report last went out to
alert_settings. Existing teams keep what they had: on, Monday at 09:00 UTC.

Revision ID: 043
Revises: 042
Create Date: 2026-12-17
"""

import sqlalchemy as sa
from alembic import op

revision = "043"
down_revision = "042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "alert_settings",
        sa.Column("weekly_report_enabled", sa.Boolean(), nullable=False, server_default=sa.true(),
                  comment="Send the weekly report"),
    )
    op.add_column(
        "alert_settings",
        sa.Column("weekly_report_weekday", sa.SmallInteger(), nullable=False, server_default="0",
                  comment="0 = Monday ... 6 = Sunday"),
    )
    op.add_column(
        "alert_settings",
        sa.Column("weekly_report_hour", sa.SmallInteger(), nullable=False, server_default="9",
                  comment="Hour of the day, UTC"),
    )
    # Existing teams count as sent now, so the deploy itself sends nobody an extra report
    op.add_column(
        "alert_settings",
        sa.Column("last_weekly_report_at", sa.DateTime(timezone=True), nullable=True, server_default=sa.func.now(),
                  comment="When the weekly report last went out; a missed hour is caught up from this"),
    )
    op.create_check_constraint(
        "ck_alert_settings_weekly_report_weekday", "alert_settings", "weekly_report_weekday BETWEEN 0 AND 6"
    )
    op.create_check_constraint(
        "ck_alert_settings_weekly_report_hour", "alert_settings", "weekly_report_hour BETWEEN 0 AND 23"
    )


def downgrade() -> None:
    op.drop_constraint("ck_alert_settings_weekly_report_hour", "alert_settings", type_="check")
    op.drop_constraint("ck_alert_settings_weekly_report_weekday", "alert_settings", type_="check")
    op.drop_column("alert_settings", "last_weekly_report_at")
    op.drop_column("alert_settings", "weekly_report_hour")
    op.drop_column("alert_settings", "weekly_report_weekday")
    op.drop_column("alert_settings", "weekly_report_enabled")
