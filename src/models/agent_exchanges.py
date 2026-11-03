from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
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


class AgentExchangePolicy(Base):
    __tablename__ = "agent_exchange_policies"
    __table_args__ = (
        CheckConstraint("accept_from IN ('everyone', 'listed')", name="ck_agent_exchange_policies_accept_from"),
        CheckConstraint("approval IN ('always', 'when_needed')", name="ck_agent_exchange_policies_approval"),
    )

    owner_user_id: Mapped[str] = mapped_column(String, primary_key=True)
    agent_id: Mapped[str] = mapped_column(String, ForeignKey("agents.id", ondelete="CASCADE"), nullable=False)
    accept_from: Mapped[str] = mapped_column(String, server_default=text("'everyone'"), nullable=False)
    allowed_emails: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"), nullable=False)
    consult_agent_ids: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"), nullable=False)
    rules: Mapped[str] = mapped_column(Text, server_default=text("''"), nullable=False)
    approval: Mapped[str] = mapped_column(String, server_default=text("'always'"), nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)


class AgentChannel(Base):
    __tablename__ = "agent_channels"
    __table_args__ = (UniqueConstraint("user_low", "user_high", name="uq_agent_channels_pair"),)

    channel_id: Mapped[str] = mapped_column(
        String, ForeignKey("chat_channels.id", ondelete="CASCADE"), primary_key=True
    )
    user_low: Mapped[str] = mapped_column(String, nullable=False)
    user_high: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)


class AgentExchange(Base):
    __tablename__ = "agent_exchanges"
    __table_args__ = (
        CheckConstraint(
            "state IN ('asked', 'proposed', 'sent', 'answered', 'declined', 'cancelled')",
            name="ck_agent_exchanges_state",
        ),
        Index("ix_agent_exchanges_thread", "thread_id", "created_at"),
        Index("ix_agent_exchanges_asker", "asker_agent_id", "created_at"),
        Index("ix_agent_exchanges_approval", "approval_question_id"),
        Index("ix_agent_exchanges_task", "answer_task_id"),
        Index("ix_agent_exchanges_checkin_at", "checkin_at", postgresql_where=text("checkin_at IS NOT NULL")),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    channel_id: Mapped[str] = mapped_column(String, ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False)
    thread_id: Mapped[str] = mapped_column(
        String, ForeignKey("chat_channel_threads.id", ondelete="CASCADE"), nullable=False
    )
    question_message_id: Mapped[str | None] = mapped_column(String, nullable=True)
    asker_agent_id: Mapped[str] = mapped_column(String, nullable=False)
    asker_user_id: Mapped[str] = mapped_column(String, nullable=False)
    answerer_agent_id: Mapped[str] = mapped_column(String, nullable=False)
    answerer_user_id: Mapped[str] = mapped_column(String, nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    why: Mapped[str] = mapped_column(Text, server_default=text("''"), nullable=False)
    state: Mapped[str] = mapped_column(String, nullable=False)
    answer_task_id: Mapped[str | None] = mapped_column(String, nullable=True)
    draft: Mapped[str | None] = mapped_column(Text, nullable=True)
    reasoning: Mapped[str | None] = mapped_column(Text, nullable=True)
    consulted: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"), nullable=False)
    options: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"), nullable=False)
    approval_question_id: Mapped[str | None] = mapped_column(String, nullable=True)
    reply_message_id: Mapped[str | None] = mapped_column(String, nullable=True)
    asker_session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    checkin_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    checkins: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    approval: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)


class AgentThreadWatch(Base):
    __tablename__ = "agent_thread_watches"
    __table_args__ = (Index("ix_agent_thread_watches_open", "thread_id", postgresql_where=text("fired_at IS NULL")),)

    id: Mapped[str] = mapped_column(String, primary_key=True)
    thread_id: Mapped[str] = mapped_column(
        String, ForeignKey("chat_channel_threads.id", ondelete="CASCADE"), nullable=False
    )
    agent_id: Mapped[str] = mapped_column(String, nullable=False)
    owner_user_id: Mapped[str] = mapped_column(String, nullable=False)
    task_id: Mapped[str | None] = mapped_column(String, nullable=True)
    after_seq: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    fired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
