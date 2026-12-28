"""add_can_edit_trades_to_personal_access_tokens

Revision ID: b7c4e19d2f60
Revises: d26af606b993
Create Date: 2026-12-24 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b7c4e19d2f60"
down_revision: str | None = "d26af606b993"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "personal_access_tokens",
        sa.Column("can_edit_trades", sa.Boolean(), server_default="false", nullable=False),
    )


def downgrade() -> None:
    op.drop_column("personal_access_tokens", "can_edit_trades")
