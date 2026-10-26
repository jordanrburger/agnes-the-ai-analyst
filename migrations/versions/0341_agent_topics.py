from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0341_agent_topics"
down_revision: str | None = "0340_agent_conversation_delivery"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("chat_sessions", sa.Column("thread_closed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("chat_sessions", sa.Column("thread_created_by", sa.String(), nullable=True))
    op.create_index(
        "idx_chat_sessions_agent_threads",
        "chat_sessions",
        ["user_email", "agent_id"],
        postgresql_where=sa.text("agent_thread IS NOT NULL"),
    )
    op.create_table(
        "agent_thread_post_receipts",
        sa.Column("producer_key", sa.String(), primary_key=True),
        sa.Column("producer_id", sa.String(), nullable=False),
        sa.Column("session_id", sa.String(), nullable=False),
        sa.Column("fingerprint", sa.String(), nullable=False),
        sa.Column("message_id", sa.String(), nullable=False),
        sa.Column("seq", sa.BigInteger(), nullable=False),
        sa.Column("response", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("idx_agent_thread_post_receipts_producer", "agent_thread_post_receipts", ["producer_id"])


def downgrade() -> None:
    op.drop_index("idx_agent_thread_post_receipts_producer", table_name="agent_thread_post_receipts")
    op.drop_table("agent_thread_post_receipts")
    op.drop_index("idx_chat_sessions_agent_threads", table_name="chat_sessions")
    op.drop_column("chat_sessions", "thread_created_by")
    op.drop_column("chat_sessions", "thread_closed_at")
