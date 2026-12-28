"""add_permissions_and_accounts_to_personal_access_tokens

Existing tokens keep what they can do. The column ``scopes`` has no default on
purpose: version 1.28.1 does not know it and must not be able to create a token
whose limits it would ignore.

Revision ID: c3d85a1f7e42
Revises: b7c4e19d2f60
Create Date: 2026-12-25 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c3d85a1f7e42"
down_revision: str | None = "b7c4e19d2f60"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("personal_access_tokens", sa.Column("scopes", postgresql.ARRAY(sa.Text()), nullable=True))
    op.add_column("personal_access_tokens", sa.Column("account_ids", postgresql.ARRAY(postgresql.UUID(as_uuid=True)), nullable=True))
    op.execute(
        """
        UPDATE personal_access_tokens
        SET scopes = ARRAY[
            'trades:read', 'trades:document', 'checkins:read', 'checkins:write', 'playbooks:read', 'playbooks:write', 'tags:write'
        ] || CASE WHEN can_edit_trades THEN ARRAY['trades:edit'] ELSE ARRAY[]::text[] END
        """
    )
    op.alter_column("personal_access_tokens", "scopes", nullable=False)
    op.create_check_constraint("ck_personal_access_tokens_scopes_not_empty", "personal_access_tokens", "cardinality(scopes) > 0")


def downgrade() -> None:
    # Tokens with a marked hash were created or edited with permissions that the older version cannot keep.
    op.execute("UPDATE personal_access_tokens SET is_revoked = true WHERE token_hash LIKE 'v2%'")
    op.drop_constraint("ck_personal_access_tokens_scopes_not_empty", "personal_access_tokens", type_="check")
    op.drop_column("personal_access_tokens", "account_ids")
    op.drop_column("personal_access_tokens", "scopes")
