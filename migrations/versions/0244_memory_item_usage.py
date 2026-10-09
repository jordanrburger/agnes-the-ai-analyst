"""memory item usage: which conversations were delivered or retrieved which item revisions

Revision ID: 0244_memory_item_usage
Revises: 0243_memory_signal_consumption
Create Date: 2026-10-09
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0244_memory_item_usage"
down_revision: str | Sequence[str] | None = "0243_memory_signal_consumption"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "memory_item_usage",
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("thread_id", sa.String(), nullable=False),
        sa.Column("item_id", sa.String(), sa.ForeignKey("memory_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=True),
        sa.Column(
            "first_seen_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.PrimaryKeyConstraint("source", "thread_id", "item_id", "revision", "kind", name="pk_memory_item_usage"),
        sa.CheckConstraint("kind IN ('delivered', 'retrieved')", name="ck_memory_item_usage_kind"),
    )
    op.create_index("idx_memory_item_usage_item_seen", "memory_item_usage", ["item_id", "first_seen_at"])


def downgrade() -> None:
    op.drop_index("idx_memory_item_usage_item_seen", table_name="memory_item_usage")
    op.drop_table("memory_item_usage")
