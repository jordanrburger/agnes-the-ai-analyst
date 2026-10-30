"""chat channels: members' contributions with guard rails and a record of every tool call, and Collaborative Sessions with invitations, member guard rails, member sessions, lent harnesses and the shared artifact's grants

Revision ID: 0407_channel_shared_context
Revises: 0406_workflow_budget_checked_at
Create Date: 2026-10-30
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0407_channel_shared_context"
down_revision: str | Sequence[str] | None = "0406_workflow_budget_checked_at"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS = (
    "mcp_connection",
    "skill",
    "plugin",
    "data_package",
    "table",
    "collection",
    "file",
    "memory_note",
    "instructions",
    "harness",
)
STATUSES = ("pending", "active", "withdrawn", "removed", "blocked", "rejected")


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def upgrade() -> None:
    op.add_column(
        "chat_channels",
        sa.Column("context_mode", sa.String(), server_default=sa.text("'floor'"), nullable=False),
    )
    op.create_check_constraint(
        "ck_chat_channels_context_mode", "chat_channels", "context_mode IN ('floor', 'contributed')"
    )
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
    op.create_index(
        "uq_chat_channels_live_source_conversation",
        "chat_channels",
        ["source_conversation_id"],
        unique=True,
        postgresql_where=sa.text("source_conversation_id IS NOT NULL AND archived_at IS NULL"),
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
    op.add_column("chat_channel_messages", sa.Column("from_thread_id", sa.String(), nullable=True))
    op.add_column("chat_channel_messages", sa.Column("on_behalf_of_user_id", sa.String(), nullable=True))
    op.add_column("chat_channel_messages", sa.Column("reply_to_message_id", sa.String(), nullable=True))

    op.create_table(
        "chat_channel_context_policy",
        sa.Column("channel_id", sa.String(), sa.ForeignKey("chat_channels.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("allowed_kinds", JSONB(), nullable=True),
        sa.Column("contributors", sa.String(), server_default=sa.text("'members'"), nullable=False),
        sa.Column("approval_required", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("updated_by_user_id", sa.String(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("contributors IN ('members', 'managers')", name="ck_chat_channel_context_policy_who"),
    )
    op.create_table(
        "chat_channel_contributions",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("channel_id", sa.String(), sa.ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("ref_id", sa.String(), nullable=True),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("options", JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("contributed_by_user_id", sa.String(), nullable=False),
        sa.Column("status", sa.String(), server_default=sa.text("'active'"), nullable=False),
        sa.Column("status_reason", sa.String(), nullable=True),
        sa.Column("status_changed_by_user_id", sa.String(), nullable=True),
        sa.Column("status_changed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(f"kind IN ({_in(KINDS)})", name="ck_chat_channel_contributions_kind"),
        sa.CheckConstraint(f"status IN ({_in(STATUSES)})", name="ck_chat_channel_contributions_status"),
    )
    op.create_index(
        "idx_chat_channel_contributions_channel", "chat_channel_contributions", ["channel_id", "status", "created_at"]
    )
    op.create_index(
        "idx_chat_channel_contributions_contributor",
        "chat_channel_contributions",
        ["contributed_by_user_id"],
        postgresql_where=sa.text("status IN ('pending', 'active')"),
    )
    op.create_index(
        "uq_chat_channel_contributions_live_ref",
        "chat_channel_contributions",
        ["channel_id", "kind", "ref_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('pending', 'active') AND ref_id IS NOT NULL"),
    )
    op.create_index(
        "uq_chat_channel_contributions_live_harness",
        "chat_channel_contributions",
        ["channel_id", "contributed_by_user_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'harness' AND status IN ('pending', 'active')"),
    )
    op.create_table(
        "chat_channel_context_blocks",
        sa.Column("channel_id", sa.String(), sa.ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("ref_id", sa.String(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("blocked_by_user_id", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("channel_id", "kind", "ref_id", name="pk_chat_channel_context_blocks"),
    )
    op.create_table(
        "chat_channel_contribution_uses",
        sa.Column(
            "contribution_id",
            sa.String(),
            sa.ForeignKey("chat_channel_contributions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("turn_id", sa.String(), nullable=False),
        sa.Column("actor_user_id", sa.String(), nullable=True),
        sa.Column("uses", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("first_used_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("contribution_id", "turn_id", name="pk_chat_channel_contribution_uses"),
    )
    op.create_index("idx_chat_channel_contribution_uses_turn", "chat_channel_contribution_uses", ["turn_id"])

    op.create_table(
        "chat_channel_guard_rails",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("enforce", JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "idx_chat_channel_guard_rails_user",
        "chat_channel_guard_rails",
        ["user_id", "updated_at"],
        postgresql_where=sa.text("retired_at IS NULL"),
    )
    op.create_table(
        "chat_channel_contribution_guard_rails",
        sa.Column(
            "contribution_id",
            sa.String(),
            sa.ForeignKey("chat_channel_contributions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("guard_rail_id", sa.String(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("enforce", JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.PrimaryKeyConstraint("contribution_id", "position", name="pk_chat_channel_contribution_guard_rails"),
    )
    op.create_table(
        "chat_channel_tool_calls",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("channel_id", sa.String(), sa.ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False),
        sa.Column("turn_id", sa.String(), nullable=True),
        sa.Column("contribution_id", sa.String(), nullable=True),
        sa.Column("contributor_user_id", sa.String(), nullable=True),
        sa.Column("actor_user_id", sa.String(), nullable=True),
        sa.Column("tool", sa.String(), nullable=False),
        sa.Column("arguments", JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("result_summary", sa.Text(), nullable=True),
        sa.Column("guard_rails", JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("blocked_by", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("classifier_decision", sa.String(), nullable=True),
        sa.Column("classifier_reason", sa.Text(), nullable=True),
        sa.Column("question_id", sa.String(), nullable=True),
        sa.CheckConstraint(
            "status IN ('done', 'blocked', 'error', 'pending')", name="ck_chat_channel_tool_calls_status"
        ),
    )
    op.create_index("idx_chat_channel_tool_calls_turn", "chat_channel_tool_calls", ["turn_id", "created_at"])
    op.create_index(
        "idx_chat_channel_tool_calls_contributor",
        "chat_channel_tool_calls",
        ["channel_id", "contributor_user_id", "created_at"],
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
    op.create_table(
        "chat_channel_artifact_grants",
        sa.Column("channel_id", sa.String(), sa.ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("previous_level", sa.String(), nullable=True),
        sa.Column("granted_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("channel_id", "user_id", "artifact_id", name="pk_chat_channel_artifact_grants"),
    )


def downgrade() -> None:
    op.drop_table("chat_channel_artifact_grants")
    op.drop_index("idx_chat_channel_member_requests_user", table_name="chat_channel_member_requests")
    op.drop_table("chat_channel_member_requests")
    op.drop_index("idx_chat_channel_guard_rail_questions_lender", table_name="chat_channel_guard_rail_questions")
    op.drop_table("chat_channel_guard_rail_questions")
    op.drop_table("chat_channel_member_guard_rails")
    op.drop_index("idx_chat_channel_invitations_user", table_name="chat_channel_invitations")
    op.drop_index("uq_chat_channel_invitations_pending", table_name="chat_channel_invitations")
    op.drop_table("chat_channel_invitations")
    op.execute("DELETE FROM chat_channel_tool_calls WHERE status = 'pending'")
    op.drop_index("idx_chat_channel_tool_calls_contributor", table_name="chat_channel_tool_calls")
    op.drop_index("idx_chat_channel_tool_calls_turn", table_name="chat_channel_tool_calls")
    op.drop_table("chat_channel_tool_calls")
    op.drop_table("chat_channel_contribution_guard_rails")
    op.drop_index("idx_chat_channel_guard_rails_user", table_name="chat_channel_guard_rails")
    op.drop_table("chat_channel_guard_rails")
    op.drop_index("idx_chat_channel_contribution_uses_turn", table_name="chat_channel_contribution_uses")
    op.drop_table("chat_channel_contribution_uses")
    op.drop_table("chat_channel_context_blocks")
    op.drop_index("uq_chat_channel_contributions_live_harness", table_name="chat_channel_contributions")
    op.drop_index("uq_chat_channel_contributions_live_ref", table_name="chat_channel_contributions")
    op.drop_index("idx_chat_channel_contributions_contributor", table_name="chat_channel_contributions")
    op.drop_index("idx_chat_channel_contributions_channel", table_name="chat_channel_contributions")
    op.drop_table("chat_channel_contributions")
    op.drop_table("chat_channel_context_policy")
    op.drop_column("chat_channel_messages", "reply_to_message_id")
    op.drop_column("chat_channel_messages", "on_behalf_of_user_id")
    op.drop_column("chat_channel_messages", "from_thread_id")
    op.drop_column("chat_channel_messages", "agent_id")
    op.drop_column("chat_channel_messages", "imported_from_conversation_id")
    op.drop_index("uq_chat_channel_threads_member_session", table_name="chat_channel_threads")
    op.drop_column("chat_channel_threads", "member_session_user_id")
    op.drop_index("uq_chat_channels_live_source_conversation", table_name="chat_channels")
    op.drop_index("idx_chat_channels_source_conversation", table_name="chat_channels")
    op.drop_column("chat_channels", "artifact_id")
    op.drop_column("chat_channels", "main_thread_id")
    op.drop_column("chat_channels", "source_conversation_id")
    op.drop_constraint("ck_chat_channels_kind", "chat_channels", type_="check")
    op.drop_column("chat_channels", "kind")
    op.drop_constraint("ck_chat_channels_context_mode", "chat_channels", type_="check")
    op.drop_column("chat_channels", "context_mode")
