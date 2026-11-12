"""knowledge_repository_leases: the Repository Writer Lease, one row per Personal Knowledge Repository

Revision ID: 0374_knowledge_repository_leases
Revises: 0373_users_slack_user_id_unique
Create Date: 2026-10-21
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0374_knowledge_repository_leases"
down_revision: str | Sequence[str] | None = "0373_users_slack_user_id_unique"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if "knowledge_repository_leases" in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        "knowledge_repository_leases",
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("holder_kind", sa.String(), nullable=True),
        sa.Column("holder_ref", sa.String(), nullable=True),
        sa.Column("holder_label", sa.String(), nullable=True),
        sa.Column("token_hash", sa.String(), nullable=True),
        sa.Column("generation", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("acquired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("user_id", name="pk_knowledge_repository_leases"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["knowledge_repositories.user_id"],
            name="fk_knowledge_repository_leases_repository",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "holder_kind IS NULL OR holder_kind IN ('laptop', 'agnes')",
            name="ck_knowledge_repository_leases_holder_kind",
        ),
    )


def downgrade() -> None:
    op.drop_table("knowledge_repository_leases")
