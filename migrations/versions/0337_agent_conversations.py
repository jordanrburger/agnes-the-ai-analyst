"""chat_sessions: one main conversation per person and agent

Revision ID: 0337_agent_conversations
Revises: 0336_data_apps_files_cache_ttl
Create Date: 2026-10-17
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0337_agent_conversations"
down_revision: str | None = "0336_data_apps_files_cache_ttl"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("chat_sessions", sa.Column("agent_thread", sa.String(), nullable=True))
    op.add_column(
        "chat_sessions",
        sa.Column("thread_agent_post_seq", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.add_column(
        "chat_sessions",
        sa.Column("thread_read_seq", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.add_column(
        "chat_sessions",
        sa.Column("thread_segment_started_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "chat_sessions",
        sa.Column("thread_segment_token_base", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.create_index(
        "uq_chat_sessions_main_conversation",
        "chat_sessions",
        ["user_email", "agent_id"],
        unique=True,
        postgresql_where=sa.text("agent_thread = 'main'"),
    )


def downgrade() -> None:
    op.drop_index("uq_chat_sessions_main_conversation", table_name="chat_sessions")
    op.drop_column("chat_sessions", "thread_segment_token_base")
    op.drop_column("chat_sessions", "thread_segment_started_at")
    op.drop_column("chat_sessions", "thread_read_seq")
    op.drop_column("chat_sessions", "thread_agent_post_seq")
    op.drop_column("chat_sessions", "agent_thread")
