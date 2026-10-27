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
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class ChatChannel(Base):
    __tablename__ = "chat_channels"
    __table_args__ = (Index("idx_chat_channels_agent", "agent_id"),)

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
    __table_args__ = (Index("idx_chat_channel_threads_channel", "channel_id", "created_at"),)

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
