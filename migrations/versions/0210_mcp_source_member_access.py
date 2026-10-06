"""Member Access for MCP sources

Revision ID: 0210_mcp_source_member_access
Revises: 0209_wallet_mandate_revision
Create Date: 2026-10-06
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0210_mcp_source_member_access"
down_revision: str | None = "0209_wallet_mandate_revision"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "mcp_source_member_access",
        sa.Column("source_id", sa.String(), nullable=False),
        sa.Column("allow_writes", sa.Boolean(), server_default=sa.text("FALSE"), nullable=False),
        sa.Column("updated_by", sa.String(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["source_id"], ["mcp_sources.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("source_id", name="pk_mcp_source_member_access"),
    )


def downgrade() -> None:
    op.drop_table("mcp_source_member_access")
