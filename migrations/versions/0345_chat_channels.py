from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0345_chat_channels"
down_revision: str | None = "0344_company_decision_usage"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "chat_channels",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("description", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("agent_id", sa.String(), nullable=False),
        sa.Column("created_by_user_id", sa.String(), nullable=False),
        sa.Column("context_epoch", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("sealed_reason", sa.String(), nullable=True),
        sa.Column("agent_gap", sa.String(), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_index("idx_chat_channels_agent", "chat_channels", ["agent_id"])
    op.create_table(
        "chat_channel_members",
        sa.Column("channel_id", sa.String(), sa.ForeignKey("chat_channels.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("user_id", sa.String(), primary_key=True),
        sa.Column("role", sa.String(), nullable=False),
        sa.Column("added_by_user_id", sa.String(), nullable=True),
        sa.Column("added_via_group_id", sa.String(), nullable=True),
        sa.Column("joined_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("left_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("role IN ('owner', 'manager', 'member')", name="ck_chat_channel_members_role"),
    )
    op.create_index(
        "idx_chat_channel_members_user",
        "chat_channel_members",
        ["user_id"],
        postgresql_where=sa.text("left_at IS NULL"),
    )
    op.create_table(
        "chat_channel_scope_items",
        sa.Column("channel_id", sa.String(), sa.ForeignKey("chat_channels.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("resource_type", sa.String(), primary_key=True),
        sa.Column("resource_id", sa.String(), primary_key=True),
        sa.Column("declared_resource_type", sa.String(), nullable=False),
        sa.Column("declared_resource_id", sa.String(), nullable=False),
        sa.Column("policy_state", sa.String(), nullable=False),
        sa.Column("added_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_table(
        "chat_channel_threads",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("channel_id", sa.String(), sa.ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("started_by_user_id", sa.String(), nullable=False),
        sa.Column("message_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("seat_fed_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("seat_epoch", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_by_user_id", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("idx_chat_channel_threads_channel", "chat_channel_threads", ["channel_id", "created_at"])
    op.create_table(
        "chat_channel_messages",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("channel_id", sa.String(), sa.ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "thread_id", sa.String(), sa.ForeignKey("chat_channel_threads.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("seq", sa.BigInteger(), nullable=False),
        sa.Column("author_kind", sa.String(), nullable=False),
        sa.Column("author_user_id", sa.String(), nullable=True),
        sa.Column("turn_id", sa.String(), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("mentions_agent", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("shared_from_private", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("thread_id", "seq", name="uq_chat_channel_messages_thread_seq"),
        sa.CheckConstraint("author_kind IN ('person', 'agent', 'system')", name="ck_chat_channel_messages_author_kind"),
    )
    op.create_table(
        "chat_channel_turns",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("channel_id", sa.String(), sa.ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "thread_id", sa.String(), sa.ForeignKey("chat_channel_threads.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("message_id", sa.String(), nullable=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("actor_user_id", sa.String(), nullable=False),
        sa.Column("attempt", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(), server_default=sa.text("'running'"), nullable=False),
        sa.Column("refusal_code", sa.String(), nullable=True),
        sa.Column("context_epoch", sa.BigInteger(), nullable=False),
        sa.Column("seat_session_id", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("kind IN ('mention', 'scheduled_post')", name="ck_chat_channel_turns_kind"),
        sa.CheckConstraint(
            "status IN ('running', 'done', 'failed', 'cancelled', 'refused')", name="ck_chat_channel_turns_status"
        ),
    )
    op.create_index(
        "uq_chat_channel_turns_running",
        "chat_channel_turns",
        ["thread_id"],
        unique=True,
        postgresql_where=sa.text("status = 'running'"),
    )
    op.create_index(
        "idx_chat_channel_turns_actor",
        "chat_channel_turns",
        ["actor_user_id"],
        postgresql_where=sa.text("status = 'running'"),
    )
    op.add_column("chat_sessions", sa.Column("channel_thread_id", sa.String(), nullable=True))
    op.create_index(
        "uq_chat_sessions_channel_thread",
        "chat_sessions",
        ["channel_thread_id"],
        unique=True,
        postgresql_where=sa.text("channel_thread_id IS NOT NULL AND archived = FALSE"),
    )
    op.add_column(
        "agents",
        sa.Column("allow_in_channels", sa.Boolean(), server_default=sa.text("FALSE"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("agents", "allow_in_channels")
    op.drop_index("uq_chat_sessions_channel_thread", table_name="chat_sessions")
    op.drop_column("chat_sessions", "channel_thread_id")
    op.drop_index("idx_chat_channel_turns_actor", table_name="chat_channel_turns")
    op.drop_index("uq_chat_channel_turns_running", table_name="chat_channel_turns")
    op.drop_table("chat_channel_turns")
    op.drop_table("chat_channel_messages")
    op.drop_index("idx_chat_channel_threads_channel", table_name="chat_channel_threads")
    op.drop_table("chat_channel_threads")
    op.drop_table("chat_channel_scope_items")
    op.drop_index("idx_chat_channel_members_user", table_name="chat_channel_members")
    op.drop_table("chat_channel_members")
    op.drop_index("idx_chat_channels_agent", table_name="chat_channels")
    op.drop_table("chat_channels")
