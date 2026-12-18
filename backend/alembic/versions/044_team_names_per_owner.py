"""Team names are unique per owner, not across all customers (HLX-054).

The unique index told anyone trying a name whether another customer had it. The app now checks a
name only against the same owner's other teams; the index stays for lookups but is no longer
unique.

The platform's own demo and load-test teams were found by name, which is only safe while names
are unique. They get a platform_role instead and are found by that. Only a team the platform
really made is tagged: the demo team must have the demo user as a member, the load-test team must
have no members (customer teams always have an owner). A customer team that already uses one of
those names keeps it and is never taken for the platform's.

Revision ID: 044
Revises: 043
Create Date: 2026-12-17
"""

import sqlalchemy as sa
from alembic import op

revision = "044"
down_revision = "043"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "teams",
        sa.Column(
            "platform_role",
            sa.String(20),
            nullable=True,
            comment="'demo' or 'load_test' for the platform's own teams; null for customers",
        ),
    )
    op.execute("""
        UPDATE teams SET platform_role = 'demo'
        WHERE name = 'Acme ML Platform'
          AND EXISTS (SELECT 1 FROM team_members m JOIN users u ON u.id = m.user_id
                      WHERE m.team_id = teams.id AND u.email = 'demo@heliox.ai')
        """)
    op.execute("""
        UPDATE teams SET platform_role = 'load_test'
        WHERE name = 'LoadTest'
          AND NOT EXISTS (SELECT 1 FROM team_members m WHERE m.team_id = teams.id)
        """)
    op.create_index(
        "uq_teams_platform_role",
        "teams",
        ["platform_role"],
        unique=True,
        postgresql_where=sa.text("platform_role IS NOT NULL"),
    )
    op.drop_index("ix_teams_name", table_name="teams")
    op.create_index("ix_teams_name", "teams", ["name"], unique=False)


def downgrade() -> None:
    bind = op.get_bind()
    shared = (
        bind.execute(sa.text("SELECT name FROM teams GROUP BY name HAVING count(*) > 1 ORDER BY name LIMIT 5"))
        .scalars()
        .all()
    )
    if shared:
        raise RuntimeError(
            "Cannot make team names unique again: these names are used by more than one team: "
            + ", ".join(shared)
            + ". Rename those teams first."
        )
    op.drop_index("ix_teams_name", table_name="teams")
    op.create_index("ix_teams_name", "teams", ["name"], unique=True)
    op.drop_index("uq_teams_platform_role", table_name="teams")
    op.drop_column("teams", "platform_role")
