"""service_account_owner: the owner group, purpose and own group of a service account.

Revision ID: 0513_service_account_owner
Revises: 0512_policy_required_identity
Create Date: 2026-11-10
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0513_service_account_owner"
down_revision: str | Sequence[str] | None = "0512_policy_required_identity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("owner_group_id", sa.String(), nullable=True))
    op.add_column("users", sa.Column("purpose", sa.Text(), nullable=True))
    op.add_column("users", sa.Column("own_group_id", sa.String(), nullable=True))
    op.create_foreign_key(
        "fk_users_owner_group_id",
        "users",
        "user_groups",
        ["owner_group_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_users_own_group_id",
        "users",
        "user_groups",
        ["own_group_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.execute(
        sa.text(
            "UPDATE users SET owner_group_id = (SELECT id FROM user_groups WHERE name = 'Admin') "
            "WHERE kind = 'service' AND owner_group_id IS NULL"
        )
    )


def downgrade() -> None:
    op.drop_constraint("fk_users_own_group_id", "users", type_="foreignkey")
    op.drop_constraint("fk_users_owner_group_id", "users", type_="foreignkey")
    op.drop_column("users", "own_group_id")
    op.drop_column("users", "purpose")
    op.drop_column("users", "owner_group_id")
