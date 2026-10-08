"""memory_signal_captures.consumed_end: how far the improvement agent has processed a conversation

Revision ID: 0229_memory_signal_consumption
Revises: 0228_memory_items_and_proposals
Create Date: 2026-10-06
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0229_memory_signal_consumption"
down_revision: str | None = "0228_memory_items_and_proposals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("memory_signal_captures", sa.Column("consumed_end", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("memory_signal_captures", "consumed_end")
