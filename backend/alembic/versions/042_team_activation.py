"""When each team first reached each activation step (HLX-078).

Adds team_activation, one row per team, and fills it for existing teams from what is already
stored: sign-up from the team, the first key from its keys, the first data from its cost and usage
rows, the first alert from its budgets and alert settings with a channel switched on. Nothing records
dashboard views yet, so that stays empty for existing teams.

Finding each team's first usage row reads usage_snapshots once (about 3 s for 10 million rows on a
laptop). It doesn't block writes.

Revision ID: 042
Revises: 041
Create Date: 2026-12-17
"""

import sqlalchemy as sa
from alembic import op

revision = "042"
down_revision = "041"
branch_labels = None
depends_on = None

STEPS = ["signed_up_at", "first_api_key_at", "first_data_at", "first_dashboard_view_at", "first_alert_at"]


def upgrade() -> None:
    op.create_table(
        "team_activation",
        sa.Column("team_id", sa.Uuid(), sa.ForeignKey("teams.id", ondelete="CASCADE"), primary_key=True),
        *[sa.Column(name, sa.DateTime(timezone=True), nullable=True) for name in STEPS],
    )
    # alert_settings.created_at has no time zone and holds UTC
    op.execute(
        """
        INSERT INTO team_activation (team_id, signed_up_at, first_api_key_at, first_data_at, first_alert_at)
        SELECT t.id,
               t.created_at,
               (SELECT min(k.created_at) FROM team_api_keys k WHERE k.team_id = t.id),
               LEAST(
                   (SELECT min(c.created_at) FROM cost_snapshots c WHERE c.team_id = t.id),
                   u.first_usage
               ),
               LEAST(
                   (SELECT min(b.created_at) FROM budget_policies b WHERE b.team_id = t.id),
                   (SELECT min(a.created_at AT TIME ZONE 'UTC') FROM alert_settings a
                     WHERE a.team_id = t.id
                       AND ((a.enable_slack AND a.slack_webhook_encrypted IS NOT NULL)
                            OR (a.enable_email AND coalesce(trim(a.email_recipients), '') <> '')))
               )
        FROM teams t
        LEFT JOIN (SELECT team_id, min(created_at) AS first_usage FROM usage_snapshots GROUP BY team_id) u
               ON u.team_id = t.id
        """
    )


def downgrade() -> None:
    op.drop_table("team_activation")
