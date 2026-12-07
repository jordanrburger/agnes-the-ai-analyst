from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

_NOW = text("CURRENT_TIMESTAMP")


class BrainScoreSet(Base):
    __tablename__ = "brain_score_sets"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    title: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW, nullable=False)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))

    __table_args__ = (Index("uq_brain_score_sets_pinned", "pinned", unique=True, postgresql_where=text("pinned")),)


class BrainScorePersona(Base):
    __tablename__ = "brain_score_personas"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    set_id: Mapped[str] = mapped_column(String, ForeignKey("brain_score_sets.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[str] = mapped_column(String, nullable=False)
    label: Mapped[str] = mapped_column(String, nullable=False)
    reach_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW, nullable=False)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (UniqueConstraint("set_id", "user_id", name="uq_brain_score_personas_set_user"),)


class BrainScoreQuestion(Base):
    __tablename__ = "brain_score_questions"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    set_id: Mapped[str] = mapped_column(String, ForeignKey("brain_score_sets.id", ondelete="CASCADE"), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    repeats: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    trusted_path: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_by: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW, nullable=False)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("repeats BETWEEN 1 AND 5", name="ck_brain_score_questions_repeats"),
        Index("ix_brain_score_questions_set_position", "set_id", "position"),
    )


class BrainScoreExpectation(Base):
    __tablename__ = "brain_score_expectations"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    question_id: Mapped[str] = mapped_column(
        String, ForeignKey("brain_score_questions.id", ondelete="CASCADE"), nullable=False
    )
    persona_id: Mapped[str] = mapped_column(
        String, ForeignKey("brain_score_personas.id", ondelete="CASCADE"), nullable=False
    )
    expected_text: Mapped[str] = mapped_column(Text, nullable=False)
    checks: Mapped[dict] = mapped_column(JSONB, nullable=False)
    checks_summary: Mapped[str] = mapped_column(Text, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    updated_by: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW, nullable=False)
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("question_id", "persona_id", name="uq_brain_score_expectations_pair"),
        Index("ix_brain_score_expectations_persona", "persona_id"),
    )


class BrainScoreRun(Base):
    __tablename__ = "brain_score_runs"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    set_id: Mapped[str] = mapped_column(String, ForeignKey("brain_score_sets.id", ondelete="CASCADE"), nullable=False)
    started_by: Mapped[str] = mapped_column(String, nullable=False)
    started_by_token_kind: Mapped[str] = mapped_column(String, nullable=False)
    agnes_version: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="queued")
    plan: Mapped[dict] = mapped_column(JSONB, nullable=False)
    plan_hash: Mapped[str] = mapped_column(String, nullable=False)
    estimate_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False)
    budget_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False)
    reserved_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False, server_default=text("0"))
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False, server_default=text("0"))
    score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    coverage: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    breakdown: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String, nullable=True)
    job_id: Mapped[str | None] = mapped_column(String, nullable=True)
    stop_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'finished', 'incomplete', 'stopped_budget', 'cancelled', "
            "'stopped_authority')",
            name="ck_brain_score_runs_status",
        ),
        UniqueConstraint("set_id", "idempotency_key", name="uq_brain_score_runs_idempotency"),
        Index("ix_brain_score_runs_set_started", "set_id", "started_at"),
    )


class BrainScoreAttempt(Base):
    __tablename__ = "brain_score_attempts"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    run_id: Mapped[str] = mapped_column(String, ForeignKey("brain_score_runs.id", ondelete="CASCADE"), nullable=False)
    question_id: Mapped[str] = mapped_column(
        String, ForeignKey("brain_score_questions.id", ondelete="CASCADE"), nullable=False
    )
    persona_id: Mapped[str] = mapped_column(
        String, ForeignKey("brain_score_personas.id", ondelete="CASCADE"), nullable=False
    )
    repeat_index: Mapped[int] = mapped_column(Integer, nullable=False)
    slot_order: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="pending")
    chat_id: Mapped[str | None] = mapped_column(String, nullable=True)
    answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    answer_grade: Mapped[str | None] = mapped_column(String, nullable=True)
    original_answer_grade: Mapped[str | None] = mapped_column(String, nullable=True)
    path_grade: Mapped[str | None] = mapped_column(String, nullable=True)
    points: Mapped[float | None] = mapped_column(Float, nullable=True)
    leak: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    steps: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False, server_default=text("0"))
    reserved_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False, server_default=text("0"))
    tools: Mapped[list | dict | None] = mapped_column(JSONB, nullable=True)
    diagnosis: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    drift: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    answer_detail: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    drift_state: Mapped[str | None] = mapped_column(String, nullable=True)
    drift_decided_by: Mapped[str | None] = mapped_column(String, nullable=True)
    drift_decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_proposal_id: Mapped[str | None] = mapped_column(String, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("run_id", "question_id", "persona_id", "repeat_index", name="uq_brain_score_attempts_slot"),
        CheckConstraint(
            "status IN ('pending', 'running', 'done', 'error', 'skipped')", name="ck_brain_score_attempts_status"
        ),
        CheckConstraint(
            "drift_state IS NULL OR drift_state IN ('open', 'confirmed', 'rejected')",
            name="ck_brain_score_attempts_drift_state",
        ),
        Index("ix_brain_score_attempts_claim", "run_id", "persona_id", "status", "slot_order"),
        Index("ix_brain_score_attempts_question_persona", "question_id", "persona_id"),
        Index(
            "ix_brain_score_attempts_open_drift",
            "run_id",
            postgresql_where=text("drift_state = 'open'"),
        ),
    )


class BrainScoreExpectationHistory(Base):
    __tablename__ = "brain_score_expectation_history"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    expectation_id: Mapped[str] = mapped_column(
        String, ForeignKey("brain_score_expectations.id", ondelete="CASCADE"), nullable=False
    )
    expected_text: Mapped[str] = mapped_column(Text, nullable=False)
    checks: Mapped[dict] = mapped_column(JSONB, nullable=False)
    checks_summary: Mapped[str] = mapped_column(Text, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    changed_by: Mapped[str] = mapped_column(String, nullable=False)
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW, nullable=False)
    reason: Mapped[str] = mapped_column(String, nullable=False)
    evidence_attempt_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("brain_score_attempts.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        CheckConstraint("reason IN ('edited', 'confirmed_drift')", name="ck_brain_score_expectation_history_reason"),
        UniqueConstraint("expectation_id", "version", name="uq_brain_score_expectation_history_version"),
    )


class BrainScoreStory(Base):
    __tablename__ = "brain_score_stories"

    set_id: Mapped[str] = mapped_column(String, ForeignKey("brain_score_sets.id", ondelete="CASCADE"), primary_key=True)
    digest: Mapped[str] = mapped_column(String, nullable=False)
    updated_by: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW, nullable=False)


class BrainScoreStoryStep(Base):
    __tablename__ = "brain_score_story_steps"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    set_id: Mapped[str] = mapped_column(
        String, ForeignKey("brain_score_stories.set_id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    persona_id: Mapped[str | None] = mapped_column(String, ForeignKey("brain_score_personas.id"), nullable=True)
    messages: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    stretch_to: Mapped[str | None] = mapped_column(String, nullable=True)
    checks: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))

    __table_args__ = (
        UniqueConstraint("set_id", "position", name="uq_brain_score_story_steps_position"),
        CheckConstraint("kind IN ('chat', 'brain')", name="ck_brain_score_story_steps_kind"),
        CheckConstraint(
            "(kind = 'chat') = (persona_id IS NOT NULL AND messages IS NOT NULL)",
            name="ck_brain_score_story_steps_chat",
        ),
        CheckConstraint("(kind = 'brain') = (stretch_to IS NOT NULL)", name="ck_brain_score_story_steps_brain"),
    )


class BrainScoreStoryRecording(Base):
    __tablename__ = "brain_score_story_recordings"

    set_id: Mapped[str] = mapped_column(
        String, ForeignKey("brain_score_stories.set_id", ondelete="CASCADE"), primary_key=True
    )
    digest: Mapped[str] = mapped_column(String, nullable=False)
    run_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("brain_score_runs.id", ondelete="SET NULL"), nullable=True
    )
    code_version: Mapped[str] = mapped_column(String, nullable=False)
    calls: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    clocks: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW, nullable=False)


class BrainScoreStoryResult(Base):
    __tablename__ = "brain_score_story_results"

    run_id: Mapped[str] = mapped_column(String, ForeignKey("brain_score_runs.id", ondelete="CASCADE"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    outcome: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    checks: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW, nullable=False)
