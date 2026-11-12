from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    PrimaryKeyConstraint,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

_NOW = text("now()")
_EMPTY_JSON_LIST = text("'[]'::jsonb")
_OPEN = text("'open'")


class ChatChannel(Base):
    __tablename__ = "chat_channels"
    __table_args__ = (
        Index("idx_chat_channels_agent", "agent_id"),
        CheckConstraint("context_mode IN ('floor', 'contributed')", name="ck_chat_channels_context_mode"),
        CheckConstraint("kind IS NULL OR kind IN ('collaborative_session')", name="ck_chat_channels_kind"),
        Index(
            "idx_chat_channels_source_conversation",
            "source_conversation_id",
            postgresql_where=text("source_conversation_id IS NOT NULL"),
        ),
        Index(
            "uq_chat_channels_live_source_conversation",
            "source_conversation_id",
            unique=True,
            postgresql_where=text("source_conversation_id IS NOT NULL AND archived_at IS NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str] = mapped_column(Text, server_default=text("''"), nullable=False)
    agent_id: Mapped[str] = mapped_column(String, nullable=False)
    created_by_user_id: Mapped[str] = mapped_column(String, nullable=False)
    context_epoch: Mapped[int] = mapped_column(BigInteger, server_default=text("0"), nullable=False)
    sealed_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    agent_gap: Mapped[str | None] = mapped_column(String, nullable=True)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
    context_mode: Mapped[str] = mapped_column(String, server_default=text("'floor'"), nullable=False)
    kind: Mapped[str | None] = mapped_column(String, nullable=True)
    source_conversation_id: Mapped[str | None] = mapped_column(String, nullable=True)
    main_thread_id: Mapped[str | None] = mapped_column(String, nullable=True)
    artifact_id: Mapped[str | None] = mapped_column(String, nullable=True)


class ChatChannelMember(Base):
    __tablename__ = "chat_channel_members"
    __table_args__ = (
        CheckConstraint("role IN ('owner', 'manager', 'member')", name="ck_chat_channel_members_role"),
        Index("idx_chat_channel_members_user", "user_id", postgresql_where=text("left_at IS NULL")),
    )

    channel_id: Mapped[str] = mapped_column(
        String, ForeignKey("chat_channels.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(String, primary_key=True)
    role: Mapped[str] = mapped_column(String, nullable=False)
    added_by_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    added_via_group_id: Mapped[str | None] = mapped_column(String, nullable=True)
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
    left_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    joined_seq_by_thread: Mapped[dict[str, int]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb"), nullable=False
    )


class ChatChannelScopeItem(Base):
    __tablename__ = "chat_channel_scope_items"

    channel_id: Mapped[str] = mapped_column(
        String, ForeignKey("chat_channels.id", ondelete="CASCADE"), primary_key=True
    )
    resource_type: Mapped[str] = mapped_column(String, primary_key=True)
    resource_id: Mapped[str] = mapped_column(String, primary_key=True)
    declared_resource_type: Mapped[str] = mapped_column(String, nullable=False)
    declared_resource_id: Mapped[str] = mapped_column(String, nullable=False)
    policy_state: Mapped[str] = mapped_column(String, nullable=False)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)


class ChatChannelThread(Base):
    __tablename__ = "chat_channel_threads"
    __table_args__ = (
        Index("idx_chat_channel_threads_channel", "channel_id", "created_at"),
        Index(
            "uq_chat_channel_threads_member_session",
            "channel_id",
            "member_session_user_id",
            unique=True,
            postgresql_where=text("member_session_user_id IS NOT NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    channel_id: Mapped[str] = mapped_column(String, ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[str] = mapped_column(String, nullable=False)
    started_by_user_id: Mapped[str] = mapped_column(String, nullable=False)
    message_seq: Mapped[int] = mapped_column(BigInteger, server_default=text("0"), nullable=False)
    seat_fed_seq: Mapped[int] = mapped_column(BigInteger, server_default=text("0"), nullable=False)
    seat_epoch: Mapped[int] = mapped_column(BigInteger, server_default=text("0"), nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_by_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    member_session_user_id: Mapped[str | None] = mapped_column(String, nullable=True)


class ChatChannelMessage(Base):
    __tablename__ = "chat_channel_messages"
    __table_args__ = (
        UniqueConstraint("thread_id", "seq", name="uq_chat_channel_messages_thread_seq"),
        CheckConstraint("author_kind IN ('person', 'agent', 'system')", name="ck_chat_channel_messages_author_kind"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    channel_id: Mapped[str] = mapped_column(String, ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False)
    thread_id: Mapped[str] = mapped_column(
        String, ForeignKey("chat_channel_threads.id", ondelete="CASCADE"), nullable=False
    )
    seq: Mapped[int] = mapped_column(BigInteger, nullable=False)
    author_kind: Mapped[str] = mapped_column(String, nullable=False)
    author_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    turn_id: Mapped[str | None] = mapped_column(String, nullable=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    mentions_agent: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    shared_from_private: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    mentioned_user_ids: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"), nullable=False)
    agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
    imported_from_conversation_id: Mapped[str | None] = mapped_column(String, nullable=True)
    from_thread_id: Mapped[str | None] = mapped_column(String, nullable=True)
    on_behalf_of_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    reply_to_message_id: Mapped[str | None] = mapped_column(String, nullable=True)


class ChatChannelTurn(Base):
    __tablename__ = "chat_channel_turns"
    __table_args__ = (
        CheckConstraint("kind IN ('mention', 'scheduled_post')", name="ck_chat_channel_turns_kind"),
        CheckConstraint(
            "status IN ('running', 'done', 'failed', 'cancelled', 'refused')", name="ck_chat_channel_turns_status"
        ),
        Index("uq_chat_channel_turns_running", "thread_id", unique=True, postgresql_where=text("status = 'running'")),
        Index("idx_chat_channel_turns_actor", "actor_user_id", postgresql_where=text("status = 'running'")),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    channel_id: Mapped[str] = mapped_column(String, ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False)
    thread_id: Mapped[str] = mapped_column(
        String, ForeignKey("chat_channel_threads.id", ondelete="CASCADE"), nullable=False
    )
    message_id: Mapped[str | None] = mapped_column(String, nullable=True)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    actor_user_id: Mapped[str] = mapped_column(String, nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, server_default=text("1"), nullable=False)
    lease_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String, server_default=text("'running'"), nullable=False)
    refusal_code: Mapped[str | None] = mapped_column(String, nullable=True)
    context_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)
    seat_session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ChatChannelReadMark(Base):
    __tablename__ = "chat_channel_read_marks"
    __table_args__ = (Index("idx_chat_channel_read_marks_user", "user_id"),)

    thread_id: Mapped[str] = mapped_column(
        String, ForeignKey("chat_channel_threads.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(String, primary_key=True)
    last_read_seq: Mapped[int] = mapped_column(BigInteger, server_default=text("0"), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)


class ChatChannelContextPolicy(Base):
    __tablename__ = "chat_channel_context_policy"
    __table_args__ = (
        CheckConstraint("contributors IN ('members', 'managers')", name="ck_chat_channel_context_policy_who"),
    )

    channel_id: Mapped[str] = mapped_column(
        String, ForeignKey("chat_channels.id", ondelete="CASCADE"), primary_key=True
    )
    allowed_kinds: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    contributors: Mapped[str] = mapped_column(String, server_default=text("'members'"), nullable=False)
    approval_required: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    updated_by_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)


class ChatChannelContribution(Base):
    __tablename__ = "chat_channel_contributions"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('mcp_connection', 'skill', 'plugin', 'data_package', 'table', 'collection', 'file', 'memory_note', 'instructions', 'harness')",
            name="ck_chat_channel_contributions_kind",
        ),
        CheckConstraint(
            "status IN ('pending', 'active', 'withdrawn', 'removed', 'blocked', 'rejected')",
            name="ck_chat_channel_contributions_status",
        ),
        Index("idx_chat_channel_contributions_channel", "channel_id", "status", "created_at"),
        Index(
            "idx_chat_channel_contributions_contributor",
            "contributed_by_user_id",
            postgresql_where=text("status IN ('pending', 'active')"),
        ),
        Index(
            "uq_chat_channel_contributions_live_ref",
            "channel_id",
            "kind",
            "ref_id",
            unique=True,
            postgresql_where=text("status IN ('pending', 'active') AND ref_id IS NOT NULL"),
        ),
        Index(
            "uq_chat_channel_contributions_live_harness",
            "channel_id",
            "contributed_by_user_id",
            unique=True,
            postgresql_where=text("kind = 'harness' AND status IN ('pending', 'active')"),
        ),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    channel_id: Mapped[str] = mapped_column(String, ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    ref_id: Mapped[str | None] = mapped_column(String, nullable=True)
    title: Mapped[str] = mapped_column(String, nullable=False)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    options: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"), nullable=False)
    contributed_by_user_id: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, server_default=text("'active'"), nullable=False)
    status_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    status_changed_by_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    status_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)


class ChatChannelContextBlock(Base):
    __tablename__ = "chat_channel_context_blocks"
    __table_args__ = (PrimaryKeyConstraint("channel_id", "kind", "ref_id", name="pk_chat_channel_context_blocks"),)

    channel_id: Mapped[str] = mapped_column(String, ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    ref_id: Mapped[str] = mapped_column(String, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    blocked_by_user_id: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)


class ChatChannelContributionUse(Base):
    __tablename__ = "chat_channel_contribution_uses"
    __table_args__ = (
        PrimaryKeyConstraint("contribution_id", "turn_id", name="pk_chat_channel_contribution_uses"),
        Index("idx_chat_channel_contribution_uses_turn", "turn_id"),
    )

    contribution_id: Mapped[str] = mapped_column(
        String, ForeignKey("chat_channel_contributions.id", ondelete="CASCADE"), nullable=False
    )
    turn_id: Mapped[str] = mapped_column(String, nullable=False)
    actor_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    uses: Mapped[int] = mapped_column(Integer, server_default=text("1"), nullable=False)
    first_used_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
    last_used_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )


class ChatChannelGuardRail(Base):
    __tablename__ = "chat_channel_guard_rails"
    __table_args__ = (
        Index(
            "idx_chat_channel_guard_rails_user",
            "user_id",
            "updated_at",
            postgresql_where=text("retired_at IS NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    enforce: Mapped[list] = mapped_column(JSONB, server_default=_EMPTY_JSON_LIST, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW, nullable=False)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ChatChannelContributionGuardRail(Base):
    __tablename__ = "chat_channel_contribution_guard_rails"
    __table_args__ = (
        PrimaryKeyConstraint("contribution_id", "position", name="pk_chat_channel_contribution_guard_rails"),
    )

    contribution_id: Mapped[str] = mapped_column(
        String, ForeignKey("chat_channel_contributions.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    guard_rail_id: Mapped[str | None] = mapped_column(String, nullable=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    enforce: Mapped[list] = mapped_column(JSONB, server_default=_EMPTY_JSON_LIST, nullable=False)


class ChatChannelToolCall(Base):
    __tablename__ = "chat_channel_tool_calls"
    __table_args__ = (
        CheckConstraint("status IN ('done', 'blocked', 'error', 'pending')", name="ck_chat_channel_tool_calls_status"),
        Index("idx_chat_channel_tool_calls_turn", "turn_id", "created_at"),
        Index("idx_chat_channel_tool_calls_contributor", "channel_id", "contributor_user_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    channel_id: Mapped[str] = mapped_column(String, ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False)
    turn_id: Mapped[str | None] = mapped_column(String, nullable=True)
    contribution_id: Mapped[str | None] = mapped_column(String, nullable=True)
    contributor_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    actor_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    tool: Mapped[str] = mapped_column(String, nullable=False)
    arguments: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"), nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False)
    result_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    guard_rails: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"), nullable=False)
    blocked_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
    classifier_decision: Mapped[str | None] = mapped_column(String, nullable=True)
    classifier_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    question_id: Mapped[str | None] = mapped_column(String, nullable=True)


class ChatChannelInvitation(Base):
    __tablename__ = "chat_channel_invitations"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'accepted', 'declined', 'cancelled')", name="ck_chat_channel_invitations_status"
        ),
        Index(
            "uq_chat_channel_invitations_pending",
            "channel_id",
            "user_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
        Index(
            "idx_chat_channel_invitations_user",
            "user_id",
            "created_at",
            postgresql_where=text("status = 'pending'"),
        ),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    channel_id: Mapped[str] = mapped_column(String, ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[str] = mapped_column(String, nullable=False)
    invited_by_user_id: Mapped[str] = mapped_column(String, nullable=False)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    drafted_guard_rails: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String, server_default=text("'pending'"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ChatChannelMemberGuardRail(Base):
    __tablename__ = "chat_channel_member_guard_rails"
    __table_args__ = (PrimaryKeyConstraint("channel_id", "user_id", name="pk_chat_channel_member_guard_rails"),)

    channel_id: Mapped[str] = mapped_column(String, ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[str] = mapped_column(String, nullable=False)
    markdown: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)


class ChatChannelGuardRailQuestion(Base):
    __tablename__ = "chat_channel_guard_rail_questions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('open', 'allowed', 'refused', 'cancelled')",
            name="ck_chat_channel_guard_rail_questions_status",
        ),
        Index("idx_chat_channel_guard_rail_questions_lender", "channel_id", "lender_user_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    channel_id: Mapped[str] = mapped_column(String, ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False)
    lender_user_id: Mapped[str] = mapped_column(String, nullable=False)
    asker_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    contribution_id: Mapped[str | None] = mapped_column(String, nullable=True)
    turn_id: Mapped[str | None] = mapped_column(String, nullable=True)
    thread_id: Mapped[str | None] = mapped_column(String, nullable=True)
    tool_call_id: Mapped[str | None] = mapped_column(String, nullable=True)
    request: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    proposal: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, server_default=text("'open'"), nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ChatChannelMemberRequest(Base):
    __tablename__ = "chat_channel_member_requests"
    __table_args__ = (
        CheckConstraint("status IN ('open', 'done')", name="ck_chat_channel_member_requests_status"),
        Index("idx_chat_channel_member_requests_user", "channel_id", "user_id", "status"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    channel_id: Mapped[str] = mapped_column(String, ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[str] = mapped_column(String, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    created_by_turn_id: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, server_default=_OPEN, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW, nullable=False)
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ChatChannelArtifactGrant(Base):
    __tablename__ = "chat_channel_artifact_grants"
    __table_args__ = (
        PrimaryKeyConstraint("channel_id", "user_id", "artifact_id", name="pk_chat_channel_artifact_grants"),
    )

    channel_id: Mapped[str] = mapped_column(String, ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[str] = mapped_column(String, nullable=False)
    artifact_id: Mapped[str] = mapped_column(String, nullable=False)
    previous_level: Mapped[str | None] = mapped_column(String, nullable=True)
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW, nullable=False)
