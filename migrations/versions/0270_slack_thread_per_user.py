"""slack thread sessions: one per person in a thread, not one per thread

Revision ID: 0270_slack_thread_per_user
Revises: 0269_agent_memory_provenance
Create Date: 2026-10-11
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0270_slack_thread_per_user"
down_revision: str | Sequence[str] | None = "0269_agent_memory_provenance"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_index("uq_chat_sessions_slack_thread", "chat_sessions")
    op.create_index(
        "uq_chat_sessions_slack_thread",
        "chat_sessions",
        ["slack_channel_id", "slack_thread_ts", "user_email"],
        unique=True,
        postgresql_where=sa.text("surface = 'slack_thread'"),
    )


def downgrade() -> None:
    op.drop_index("uq_chat_sessions_slack_thread", "chat_sessions")
    op.execute(
        "UPDATE chat_sessions s SET surface = 'web', archived = TRUE FROM chat_sessions keep "
        "WHERE s.surface = 'slack_thread' AND keep.surface = 'slack_thread' "
        "AND s.slack_channel_id = keep.slack_channel_id AND s.slack_thread_ts = keep.slack_thread_ts "
        "AND (s.started_at, s.id) > (keep.started_at, keep.id)"
    )
    op.create_index(
        "uq_chat_sessions_slack_thread",
        "chat_sessions",
        ["slack_channel_id", "slack_thread_ts"],
        unique=True,
        postgresql_where=sa.text("surface = 'slack_thread'"),
    )
