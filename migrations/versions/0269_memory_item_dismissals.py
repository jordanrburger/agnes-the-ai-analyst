"""memory item dismissals, and the conflict key for problem reports on memory items

Revision ID: 0269_memory_item_dismissals
Revises: 0268_marketplace_token_expiry
Create Date: 2026-10-11
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0269_memory_item_dismissals"
down_revision: str | Sequence[str] | None = "0268_marketplace_token_expiry"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "memory_item_dismissals",
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("item_id", sa.String(), sa.ForeignKey("memory_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "dismissed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.PrimaryKeyConstraint("user_id", "item_id", name="pk_memory_item_dismissals"),
    )
    op.create_index("idx_memory_item_dismissals_item", "memory_item_dismissals", ["item_id"])
    op.create_index(
        "uq_memory_signals_item_report",
        "memory_signals",
        ["source", "thread_id", "capture_id"],
        unique=True,
        postgresql_where=sa.text("origin = 'item_report'"),
    )


def downgrade() -> None:
    op.drop_index("uq_memory_signals_item_report", table_name="memory_signals")
    op.drop_index("idx_memory_item_dismissals_item", table_name="memory_item_dismissals")
    op.drop_table("memory_item_dismissals")
