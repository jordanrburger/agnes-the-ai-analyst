"""memory signals: an owner for personal signals and personal declines

Revision ID: 0307_memory_signals_personal
Revises: 0306_artifact_follows_and_events
Create Date: 2026-10-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0307_memory_signals_personal"
down_revision: str | Sequence[str] | None = "0306_artifact_follows_and_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("memory_signals", sa.Column("owner_user_id", sa.String(), nullable=True))
    op.create_index(
        "uq_memory_signals_personal_decline",
        "memory_signals",
        ["owner_user_id", "content_hash"],
        unique=True,
        postgresql_where=sa.text("origin = 'personal_decline'"),
    )
    op.create_index(
        "uq_memory_signals_personal_capture",
        "memory_signals",
        ["owner_user_id", "source", "thread_id", "content_hash"],
        unique=True,
        postgresql_where=sa.text("origin = 'personal_capture'"),
    )
    op.create_index(
        "idx_memory_signals_owner",
        "memory_signals",
        ["owner_user_id"],
        postgresql_where=sa.text("owner_user_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("idx_memory_signals_owner", table_name="memory_signals")
    op.drop_index("uq_memory_signals_personal_capture", table_name="memory_signals")
    op.drop_index("uq_memory_signals_personal_decline", table_name="memory_signals")
    op.drop_column("memory_signals", "owner_user_id")
