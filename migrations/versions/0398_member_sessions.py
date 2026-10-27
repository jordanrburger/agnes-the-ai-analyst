"""chat channels: messages one session's agent sends into another session of a Collaborative Session, and the requests the main session addresses to a member

Revision ID: 0398_member_sessions
Revises: 0397_google_chat_reply_watches
Create Date: 2026-10-21
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0398_member_sessions"
down_revision: str | Sequence[str] | None = "0397_google_chat_reply_watches"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("chat_channel_messages", sa.Column("from_thread_id", sa.String(), nullable=True))
    op.add_column("chat_channel_messages", sa.Column("on_behalf_of_user_id", sa.String(), nullable=True))
    op.add_column("chat_channel_messages", sa.Column("reply_to_message_id", sa.String(), nullable=True))
    op.create_table(
        "chat_channel_member_requests",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("channel_id", sa.String(), sa.ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("created_by_turn_id", sa.String(), nullable=True),
        sa.Column("status", sa.String(), server_default=sa.text("'open'"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("done_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('open', 'done')", name="ck_chat_channel_member_requests_status"),
    )
    op.create_index(
        "idx_chat_channel_member_requests_user",
        "chat_channel_member_requests",
        ["channel_id", "user_id", "status"],
    )


def downgrade() -> None:
    op.drop_index("idx_chat_channel_member_requests_user", table_name="chat_channel_member_requests")
    op.drop_table("chat_channel_member_requests")
    op.drop_column("chat_channel_messages", "reply_to_message_id")
    op.drop_column("chat_channel_messages", "on_behalf_of_user_id")
    op.drop_column("chat_channel_messages", "from_thread_id")
