from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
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
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base
from src.models.brain_testing import TestRunTagged


class MemorySignal(TestRunTagged, Base):
    __tablename__ = "memory_signals"
    mirrored_from: Mapped[str | None] = mapped_column(String, nullable=True)

    id: Mapped[str] = mapped_column(String, primary_key=True)
    source: Mapped[str] = mapped_column(String, nullable=False)
    thread_id: Mapped[str] = mapped_column(String, nullable=False)
    signal_ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    prompt_version: Mapped[int] = mapped_column(Integer, nullable=False)
    conversation_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    signal_kind: Mapped[str] = mapped_column(String, nullable=False)
    subject: Mapped[str] = mapped_column(String, nullable=False)
    statement: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    evidence_quote: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    evidence_turn_ids: Mapped[list | None] = mapped_column(JSON, nullable=True)
    audience_hint: Mapped[str | None] = mapped_column(String, nullable=True)
    entities: Mapped[list | None] = mapped_column(JSON, nullable=True)
    pii_findings: Mapped[list | None] = mapped_column(JSON, nullable=True)
    model: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    origin: Mapped[str] = mapped_column(String, nullable=False, server_default="session_analysis")
    turn_id: Mapped[str | None] = mapped_column(String, nullable=True)
    capture_id: Mapped[str | None] = mapped_column(String, nullable=True)
    confirmed_by_user: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    consumed_by_proposal_id: Mapped[str | None] = mapped_column(String, nullable=True)
    claimed_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    source_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    external_id: Mapped[str | None] = mapped_column(String, nullable=True)
    approved_upstream: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String, nullable=True)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    owner_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    author_user_id: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        Index(
            "uq_memory_signals_conversation",
            "source",
            "thread_id",
            "signal_ordinal",
            "prompt_version",
            unique=True,
            postgresql_where=text("origin = 'session_analysis'"),
        ),
        Index(
            "uq_memory_signals_capture",
            "source",
            "thread_id",
            "turn_id",
            "capture_id",
            unique=True,
            postgresql_where=text("origin = 'explicit_capture'"),
        ),
        Index(
            "uq_memory_signals_item_report",
            "source",
            "thread_id",
            "capture_id",
            unique=True,
            postgresql_where=text("origin = 'item_report'"),
        ),
        Index(
            "uq_memory_signals_external",
            "source",
            "source_ref",
            "external_id",
            unique=True,
            postgresql_where=text("origin = 'external_kb'"),
        ),
        Index(
            "idx_memory_signals_direct_unconsumed",
            "created_at",
            postgresql_where=text("origin <> 'session_analysis' AND consumed_at IS NULL"),
        ),
        Index(
            "uq_memory_signals_open_question",
            "source",
            "thread_id",
            "capture_id",
            unique=True,
            postgresql_where=text("origin = 'open_question'"),
        ),
        Index("idx_memory_signals_kind_created", "signal_kind", "created_at"),
        Index("idx_memory_signals_conversation", "source", "thread_id"),
        Index(
            "uq_memory_signals_personal_decline",
            "owner_user_id",
            "content_hash",
            unique=True,
            postgresql_where=text("origin = 'personal_decline'"),
        ),
        Index(
            "uq_memory_signals_personal_capture",
            "owner_user_id",
            "source",
            "thread_id",
            "content_hash",
            unique=True,
            postgresql_where=text("origin = 'personal_capture'"),
        ),
        Index("idx_memory_signals_owner", "owner_user_id", postgresql_where=text("owner_user_id IS NOT NULL")),
        Index(
            "uq_memory_signals_agent_capture",
            "agent_id",
            "source",
            "thread_id",
            "content_hash",
            unique=True,
            postgresql_where=text("origin = 'agent_capture'"),
        ),
        Index(
            "uq_memory_signals_agent_decline",
            "agent_id",
            "content_hash",
            unique=True,
            postgresql_where=text("origin = 'agent_decline'"),
        ),
        Index("idx_memory_signals_agent", "agent_id", postgresql_where=text("agent_id IS NOT NULL")),
    )


class MemorySignalCapture(TestRunTagged, Base):
    __tablename__ = "memory_signal_captures"

    source: Mapped[str] = mapped_column(String, nullable=False)
    thread_id: Mapped[str] = mapped_column(String, nullable=False)
    prompt_version: Mapped[int] = mapped_column(Integer, nullable=False)
    conversation_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    knowledge_signals: Mapped[list | None] = mapped_column(JSON, nullable=True)
    consumed_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        PrimaryKeyConstraint("source", "thread_id", "prompt_version", name="pk_memory_signal_captures"),
        Index("idx_memory_signal_captures_status", "source", "prompt_version", "status"),
    )


class MemoryOpenQuestion(TestRunTagged, Base):
    __tablename__ = "memory_open_questions"
    mirrored_from: Mapped[str | None] = mapped_column(String, nullable=True)

    question_key: Mapped[str] = mapped_column(Text, primary_key=True)
    question_id: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String, nullable=False)
    decided_by: Mapped[str | None] = mapped_column(String, nullable=True)
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    answer_signal_id: Mapped[str | None] = mapped_column(String, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    considered_threads: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    decision_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("company_decisions.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        CheckConstraint("status IN ('answered', 'dismissed', 'decided')", name="ck_memory_open_questions_status"),
    )


class MemoryOpenQuestionGroup(TestRunTagged, Base):
    __tablename__ = "memory_open_question_groups"
    mirrored_from: Mapped[str | None] = mapped_column(String, nullable=True)

    question_key: Mapped[str] = mapped_column(Text, nullable=False)
    group_id: Mapped[str | None] = mapped_column(String, nullable=True)
    split: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    domain_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("memory_domains.id", ondelete="SET NULL"), nullable=True
    )
    updated_by: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        PrimaryKeyConstraint("question_key", name="pk_memory_open_question_groups"),
        CheckConstraint("NOT split OR group_id IS NULL", name="ck_memory_open_question_groups_split"),
        Index("ix_memory_open_question_groups_group", "group_id"),
    )


class MemoryQuestionAsk(TestRunTagged, Base):
    __tablename__ = "memory_question_asks"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    question_id: Mapped[str] = mapped_column(String, nullable=False)
    question_key: Mapped[str] = mapped_column(Text, nullable=False)
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    channel: Mapped[str] = mapped_column(String, nullable=False)
    chat_id: Mapped[str | None] = mapped_column(String, nullable=True)
    turn_id: Mapped[str | None] = mapped_column(String, nullable=True)
    match: Mapped[str | None] = mapped_column(String, nullable=True)
    routed_as: Mapped[str | None] = mapped_column(String, nullable=True)
    asked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    outcome: Mapped[str | None] = mapped_column(String, nullable=True)
    outcome_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    answer_signal_id: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        CheckConstraint("channel IN ('inbox', 'chat')", name="ck_memory_question_asks_channel"),
        CheckConstraint(
            "outcome IS NULL OR outcome IN ('answered', 'not_me', 'dismissed', 'expired', 'escalated')",
            name="ck_memory_question_asks_outcome",
        ),
        CheckConstraint("(outcome IS NULL) = (outcome_at IS NULL)", name="ck_memory_question_asks_outcome_at"),
        CheckConstraint(
            "routed_as IS NULL OR routed_as IN ('metric_owner', 'teacher', 'curator', 'decision_owner', 'admin')",
            name="ck_memory_question_asks_routed_as",
        ),
        Index("ix_memory_question_asks_user_asked", "user_id", "asked_at"),
        Index("ix_memory_question_asks_question", "question_key"),
        Index(
            "uq_memory_question_asks_chat",
            "chat_id",
            unique=True,
            postgresql_where=text("channel = 'chat'"),
        ),
    )


class MemorySignalPlacement(TestRunTagged, Base):
    __tablename__ = "memory_signal_placements"

    signal_id: Mapped[str] = mapped_column(
        String, ForeignKey("memory_signals.id", ondelete="CASCADE", name="fk_memory_signal_placements_signal")
    )
    place: Mapped[str] = mapped_column(String, nullable=False)
    subject_kind: Mapped[str | None] = mapped_column(String, nullable=True)
    subject: Mapped[str | None] = mapped_column(String, nullable=True)
    scope: Mapped[str | None] = mapped_column(String, nullable=True)
    states_rule: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    reason: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    proposal_id: Mapped[str | None] = mapped_column(String, nullable=True)
    topic_id: Mapped[str | None] = mapped_column(String, nullable=True)
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    placed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)

    __table_args__ = (
        PrimaryKeyConstraint("signal_id", name="pk_memory_signal_placements"),
        CheckConstraint(
            "place IN ('definition', 'brief', 'question', 'drop', 'data_request')",
            name="ck_memory_signal_placements_place",
        ),
        CheckConstraint(
            "subject_kind IS NULL OR subject_kind IN ('existing_table', 'new_table', 'access', 'document')",
            name="ck_memory_signal_placements_subject_kind",
        ),
        Index("ix_memory_signal_placements_place_settled", "place", "settled_at"),
    )
