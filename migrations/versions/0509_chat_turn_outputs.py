"""chat_turn_outputs: the outputs/ files each chat turn produced, recorded without an object store

Revision ID: 0509_chat_turn_outputs
Revises: 0508_mcp_sources_display_name
Create Date: 2026-11-09
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0509_chat_turn_outputs"
down_revision: str | Sequence[str] | None = "0508_mcp_sources_display_name"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "chat_turn_outputs",
        sa.Column("session_id", sa.String(), sa.ForeignKey("chat_sessions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("turn_id", sa.String(), nullable=False),
        sa.Column("path", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column(
            "recorded_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.PrimaryKeyConstraint("session_id", "turn_id", "path", name="pk_chat_turn_outputs"),
    )


def downgrade() -> None:
    op.drop_table("chat_turn_outputs")
