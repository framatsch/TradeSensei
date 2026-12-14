"""add_snaptrade_account_type

Revision ID: e1f2a3b4c5d6
Revises: d885188dc385
Create Date: 2026-12-14 12:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e1f2a3b4c5d6"
down_revision: str | None = "d885188dc385"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the lowercase enum value used by AccountType.values_callable."""
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE accounttype ADD VALUE IF NOT EXISTS 'snaptrade'")


def downgrade() -> None:
    """Keep the unused enum value; PostgreSQL cannot safely drop enum members."""
    pass
