from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    PrimaryKeyConstraint,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

QUESTION_STATES: tuple[str, ...] = ("open", "answered", "expired", "cancelled")


class AgentContact(Base):
    __tablename__ = "agent_contacts"

    agent_id: Mapped[str] = mapped_column(String, ForeignKey("agents.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    added_by_user_id: Mapped[str] = mapped_column(String, nullable=False)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    is_backup: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    added_as_contact: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))

    __table_args__ = (PrimaryKeyConstraint("agent_id", "user_id"), Index("ix_agent_contacts_user", "user_id"))


class AgentQuestion(Base):
    __tablename__ = "agent_questions"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    task_id: Mapped[str] = mapped_column(String, ForeignKey("agent_tasks.id", ondelete="CASCADE"), nullable=False)
    agent_id: Mapped[str] = mapped_column(String, ForeignKey("agents.id", ondelete="CASCADE"), nullable=False)
    asked_by_run_id: Mapped[str] = mapped_column(String, nullable=False)
    addressee_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    question_text: Mapped[str] = mapped_column(Text, nullable=False)
    tried_text: Mapped[str] = mapped_column(Text, nullable=False)
    timezone: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'UTC'"))
    addressee_message_id: Mapped[str | None] = mapped_column(String, nullable=True)
    owner_message_id: Mapped[str | None] = mapped_column(String, nullable=True)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'open'"))
    asked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    remind_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    answer_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    late_answer_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    late_answer_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    answered_by_user_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    handover_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("state IN ('open', 'answered', 'expired', 'cancelled')", name="ck_agent_questions_state"),
        Index("uq_agent_questions_run", "asked_by_run_id", unique=True),
        Index("uq_agent_questions_one_open", "task_id", unique=True, postgresql_where=text("state = 'open'")),
        Index("ix_agent_questions_addressee", "addressee_user_id", "asked_at"),
        Index("ix_agent_questions_message", "addressee_message_id"),
        Index(
            "ix_agent_questions_open_deadlines",
            "remind_at",
            "expires_at",
            postgresql_where=text("state = 'open'"),
        ),
        Index(
            "ix_agent_questions_handover",
            "handover_at",
            postgresql_where=text("state = 'open' AND handover_at IS NOT NULL"),
        ),
    )


class AgentQuestionHop(Base):
    __tablename__ = "agent_question_hops"

    question_id: Mapped[str] = mapped_column(
        String, ForeignKey("agent_questions.id", ondelete="CASCADE"), primary_key=True
    )
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(String, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    handed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    card_message_id: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        CheckConstraint("role IN ('owner', 'backup', 'manager')", name="ck_agent_question_hops_role"),
        Index("ix_agent_question_hops_user", "user_id"),
        Index("ix_agent_question_hops_message", "card_message_id"),
    )
