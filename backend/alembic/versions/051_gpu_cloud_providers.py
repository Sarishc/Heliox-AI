"""Nebius and CoreWeave as cost sources.

Revision ID: 051
Revises: 050
"""

from alembic import op

revision = "051"
down_revision = "050"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TYPE integrationprovider ADD VALUE IF NOT EXISTS 'nebius'")
        op.execute("ALTER TYPE integrationprovider ADD VALUE IF NOT EXISTS 'coreweave'")


def downgrade() -> None:
    """PostgreSQL can't remove a value from an enum; an unused one does no harm."""
