"""powerbi_sync_groups: the Power BI sync's model owners, its read-time watermark and the reserved pbi: group names.

Revision ID: 0517_powerbi_sync_groups
Revises: 0516_data_app_scaling_decisions
Create Date: 2026-11-10
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0517_powerbi_sync_groups"
down_revision: str | Sequence[str] | None = "0516_data_app_scaling_decisions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "powerbi_sync_models",
        sa.Column("model_id", sa.String(), nullable=False),
        sa.Column("owner_id", sa.String(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("model_id"),
    )
    op.create_index("ix_powerbi_sync_models_owner_id", "powerbi_sync_models", ["owner_id"], unique=False)
    op.create_table(
        "sync_writer_watermarks",
        sa.Column("owner_id", sa.String(), nullable=False),
        sa.Column("last_read_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("owner_id"),
    )
    op.execute(
        "ALTER TABLE user_groups ADD CONSTRAINT ck_user_groups_pbi_reserved "
        "CHECK (lower(name) NOT LIKE 'pbi:%' OR created_by IS NOT DISTINCT FROM 'system:powerbi-sync') NOT VALID"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE user_groups DROP CONSTRAINT ck_user_groups_pbi_reserved")
    op.drop_table("sync_writer_watermarks")
    op.drop_index("ix_powerbi_sync_models_owner_id", table_name="powerbi_sync_models")
    op.drop_table("powerbi_sync_models")
