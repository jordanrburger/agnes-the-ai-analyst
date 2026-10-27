"""MCP Source instructions received at connection and approved by an admin

Revision ID: 0419_mcp_source_instructions
Revises: 0418_usage_turn_days_long_prompt
Create Date: 2026-10-26
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0419_mcp_source_instructions"
down_revision: str | Sequence[str] | None = "0418_usage_turn_days_long_prompt"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "mcp_source_instructions",
        sa.Column("source_id", sa.String(), nullable=False),
        sa.Column("received_text", sa.Text(), nullable=False),
        sa.Column("received_sha", sa.String(), nullable=False),
        sa.Column("received_chars", sa.Integer(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("approved_text", sa.Text(), nullable=True),
        sa.Column("approved_sha", sa.String(), nullable=True),
        sa.Column("approved_by", sa.String(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["source_id"], ["mcp_sources.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("source_id", name="pk_mcp_source_instructions"),
    )


def downgrade() -> None:
    op.drop_table("mcp_source_instructions")
