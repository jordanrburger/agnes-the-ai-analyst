"""chat channels: Collaborative Sessions promoted from a conversation, invitations, a guard rails document per member, member sessions, lent harnesses and the questions the decision function asks a lender

Revision ID: 0409_collaborative_sessions
Revises: 0408_channel_guard_rails
Create Date: 2026-10-21
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0409_collaborative_sessions"
down_revision: str | Sequence[str] | None = "0408_channel_guard_rails"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_KINDS = (
    "mcp_connection",
    "skill",
    "plugin",
    "data_package",
    "table",
    "collection",
    "file",
    "memory_note",
    "instructions",
)
NEW_KINDS = (*OLD_KINDS, "harness")


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def upgrade() -> None:
    op.add_column("chat_channels", sa.Column("kind", sa.String(), nullable=True))
    op.create_check_constraint(
        "ck_chat_channels_kind", "chat_channels", "kind IS NULL OR kind IN ('collaborative_session')"
    )
    op.add_column("chat_channels", sa.Column("source_conversation_id", sa.String(), nullable=True))
    op.add_column("chat_channels", sa.Column("main_thread_id", sa.String(), nullable=True))
    op.add_column("chat_channels", sa.Column("artifact_id", sa.String(), nullable=True))
    op.create_index(
        "idx_chat_channels_source_conversation",
        "chat_channels",
        ["source_conversation_id"],
        postgresql_where=sa.text("source_conversation_id IS NOT NULL"),
    )
    op.add_column("chat_channel_threads", sa.Column("member_session_user_id", sa.String(), nullable=True))
    op.create_index(
        "uq_chat_channel_threads_member_session",
        "chat_channel_threads",
        ["channel_id", "member_session_user_id"],
        unique=True,
        postgresql_where=sa.text("member_session_user_id IS NOT NULL"),
    )
    op.add_column("chat_channel_messages", sa.Column("imported_from_conversation_id", sa.String(), nullable=True))
    op.add_column("chat_channel_messages", sa.Column("agent_id", sa.String(), nullable=True))

    op.drop_constraint("ck_chat_channel_contributions_kind", "chat_channel_contributions", type_="check")
    op.create_check_constraint(
        "ck_chat_channel_contributions_kind", "chat_channel_contributions", f"kind IN ({_in(NEW_KINDS)})"
    )
    op.create_index(
        "uq_chat_channel_contributions_live_harness",
        "chat_channel_contributions",
        ["channel_id", "contributed_by_user_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'harness' AND status IN ('pending', 'active')"),
    )

    op.create_table(
        "chat_channel_invitations",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("channel_id", sa.String(), sa.ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("invited_by_user_id", sa.String(), nullable=False),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("drafted_guard_rails", sa.Text(), nullable=True),
        sa.Column("status", sa.String(), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'declined', 'cancelled')", name="ck_chat_channel_invitations_status"
        ),
    )
    op.create_index(
        "uq_chat_channel_invitations_pending",
        "chat_channel_invitations",
        ["channel_id", "user_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index(
        "idx_chat_channel_invitations_user",
        "chat_channel_invitations",
        ["user_id", "created_at"],
        postgresql_where=sa.text("status = 'pending'"),
    )

    op.create_table(
        "chat_channel_member_guard_rails",
        sa.Column("channel_id", sa.String(), sa.ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("markdown", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("channel_id", "user_id", name="pk_chat_channel_member_guard_rails"),
    )

    op.create_table(
        "chat_channel_guard_rail_questions",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("channel_id", sa.String(), sa.ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False),
        sa.Column("lender_user_id", sa.String(), nullable=False),
        sa.Column("asker_user_id", sa.String(), nullable=True),
        sa.Column("contribution_id", sa.String(), nullable=True),
        sa.Column("turn_id", sa.String(), nullable=True),
        sa.Column("thread_id", sa.String(), nullable=True),
        sa.Column("tool_call_id", sa.String(), nullable=True),
        sa.Column("request", JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("proposal", sa.String(), nullable=True),
        sa.Column("status", sa.String(), server_default=sa.text("'open'"), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('open', 'allowed', 'refused', 'cancelled')", name="ck_chat_channel_guard_rail_questions_status"
        ),
    )
    op.create_index(
        "idx_chat_channel_guard_rail_questions_lender",
        "chat_channel_guard_rail_questions",
        ["channel_id", "lender_user_id", "created_at"],
    )

    op.add_column("chat_channel_tool_calls", sa.Column("classifier_decision", sa.String(), nullable=True))
    op.add_column("chat_channel_tool_calls", sa.Column("classifier_reason", sa.Text(), nullable=True))
    op.add_column("chat_channel_tool_calls", sa.Column("question_id", sa.String(), nullable=True))
    op.drop_constraint("ck_chat_channel_tool_calls_status", "chat_channel_tool_calls", type_="check")
    op.create_check_constraint(
        "ck_chat_channel_tool_calls_status",
        "chat_channel_tool_calls",
        "status IN ('done', 'blocked', 'error', 'pending')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_chat_channel_tool_calls_status", "chat_channel_tool_calls", type_="check")
    op.execute("DELETE FROM chat_channel_tool_calls WHERE status = 'pending'")
    op.create_check_constraint(
        "ck_chat_channel_tool_calls_status", "chat_channel_tool_calls", "status IN ('done', 'blocked', 'error')"
    )
    op.drop_column("chat_channel_tool_calls", "question_id")
    op.drop_column("chat_channel_tool_calls", "classifier_reason")
    op.drop_column("chat_channel_tool_calls", "classifier_decision")
    op.drop_index("idx_chat_channel_guard_rail_questions_lender", table_name="chat_channel_guard_rail_questions")
    op.drop_table("chat_channel_guard_rail_questions")
    op.drop_table("chat_channel_member_guard_rails")
    op.drop_index("idx_chat_channel_invitations_user", table_name="chat_channel_invitations")
    op.drop_index("uq_chat_channel_invitations_pending", table_name="chat_channel_invitations")
    op.drop_table("chat_channel_invitations")
    op.drop_index("uq_chat_channel_contributions_live_harness", table_name="chat_channel_contributions")
    op.execute("DELETE FROM chat_channel_contributions WHERE kind = 'harness'")
    op.drop_constraint("ck_chat_channel_contributions_kind", "chat_channel_contributions", type_="check")
    op.create_check_constraint(
        "ck_chat_channel_contributions_kind", "chat_channel_contributions", f"kind IN ({_in(OLD_KINDS)})"
    )
    op.drop_column("chat_channel_messages", "agent_id")
    op.drop_column("chat_channel_messages", "imported_from_conversation_id")
    op.drop_index("uq_chat_channel_threads_member_session", table_name="chat_channel_threads")
    op.drop_column("chat_channel_threads", "member_session_user_id")
    op.drop_index("idx_chat_channels_source_conversation", table_name="chat_channels")
    op.drop_column("chat_channels", "artifact_id")
    op.drop_column("chat_channels", "main_thread_id")
    op.drop_column("chat_channels", "source_conversation_id")
    op.drop_constraint("ck_chat_channels_kind", "chat_channels", type_="check")
    op.drop_column("chat_channels", "kind")
