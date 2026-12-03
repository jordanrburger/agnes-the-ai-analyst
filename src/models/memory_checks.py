from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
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

_NOW = text("CURRENT_TIMESTAMP")


class MemoryCheck(Base):
    __tablename__ = "memory_checks"
    mirrored_from: Mapped[str | None] = mapped_column(String, nullable=True)

    id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String, nullable=False, server_default="question")
    title: Mapped[str] = mapped_column(String, nullable=False, server_default="")
    question: Mapped[str] = mapped_column(Text, nullable=False)
    agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    expectations: Mapped[dict] = mapped_column(JSONB, nullable=False)
    origin: Mapped[str] = mapped_column(String, nullable=False)
    source_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    proposal_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("improvement_proposals.id", ondelete="SET NULL"), nullable=True
    )
    item_id: Mapped[str | None] = mapped_column(String, ForeignKey("memory_items.id", ondelete="CASCADE"), nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="active")
    runs_per_check: Mapped[int] = mapped_column(Integer, nullable=False)
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW, nullable=False)

    __table_args__ = (
        CheckConstraint("kind IN ('question')", name="ck_memory_checks_kind"),
        CheckConstraint("status IN ('active', 'superseded', 'retired')", name="ck_memory_checks_status"),
        CheckConstraint("origin IN ('from_proposal', 'authored')", name="ck_memory_checks_origin"),
        Index("idx_memory_checks_proposal", "proposal_id"),
        Index("idx_memory_checks_item_status", "item_id", "status"),
    )


class MemoryCheckEvaluation(Base):
    __tablename__ = "memory_check_evaluations"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    proposal_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("improvement_proposals.id", ondelete="CASCADE"), nullable=True
    )
    item_id: Mapped[str | None] = mapped_column(String, ForeignKey("memory_items.id", ondelete="CASCADE"), nullable=True)
    item_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    trigger: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="running")
    reason: Mapped[str | None] = mapped_column(String, nullable=True)
    runs_per_arm: Mapped[int] = mapped_column(Integer, nullable=False)
    margin: Mapped[float] = mapped_column(Float, nullable=False)
    regression_check_ids: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    baseline_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    candidate_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    cost_usd: Mapped[float] = mapped_column(Float, nullable=False, server_default="0")
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    leased_by: Mapped[str | None] = mapped_column(String, nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("trigger IN ('proposal', 'manual', 'recheck')", name="ck_memory_check_evaluations_trigger"),
        CheckConstraint(
            "(trigger = 'recheck' AND item_id IS NOT NULL AND proposal_id IS NULL) "
            "OR (trigger <> 'recheck' AND proposal_id IS NOT NULL AND item_id IS NULL)",
            name="ck_memory_check_evaluations_subject",
        ),
        CheckConstraint(
            "status IN ('running', 'verified', 'unverified', 'abandoned')", name="ck_memory_check_evaluations_status"
        ),
        Index("idx_memory_check_evaluations_proposal", "proposal_id", "started_at"),
        Index(
            "uq_memory_check_evaluations_running",
            "proposal_id",
            unique=True,
            postgresql_where=text("status = 'running'"),
        ),
        Index("idx_memory_check_evaluations_item", "item_id", "started_at"),
        Index(
            "uq_memory_check_evaluations_running_item",
            "item_id",
            unique=True,
            postgresql_where=text("status = 'running' AND item_id IS NOT NULL"),
        ),
    )


class MemoryCheckRun(Base):
    __tablename__ = "memory_check_runs"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    evaluation_id: Mapped[str] = mapped_column(
        String, ForeignKey("memory_check_evaluations.id", ondelete="CASCADE"), nullable=False
    )
    check_id: Mapped[str] = mapped_column(String, ForeignKey("memory_checks.id", ondelete="CASCADE"), nullable=False)
    arm: Mapped[str] = mapped_column(String, nullable=False)
    role: Mapped[str] = mapped_column(String, nullable=False)
    overlay: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    verdict: Mapped[str | None] = mapped_column(String, nullable=True)
    passes: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    detail: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    retrieval_set: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    attempts_detail: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    knowledge_fingerprint: Mapped[str | None] = mapped_column(String, nullable=True)
    model: Mapped[str | None] = mapped_column(String, nullable=True)
    tokens_in: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    tokens_out: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    cost_usd: Mapped[float] = mapped_column(Float, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW, nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("arm IN ('baseline', 'candidate')", name="ck_memory_check_runs_arm"),
        CheckConstraint("role IN ('proposal', 'regression', 'recheck')", name="ck_memory_check_runs_role"),
        CheckConstraint(
            "verdict IS NULL OR verdict IN ('pass', 'fail', 'flaky', 'error')", name="ck_memory_check_runs_verdict"
        ),
        UniqueConstraint("evaluation_id", "check_id", "arm", name="uq_memory_check_runs_eval_check_arm"),
    )


class MemoryCheckAttempt(Base):
    __tablename__ = "memory_check_attempts"

    session_id: Mapped[str] = mapped_column(String, primary_key=True)
    run_id: Mapped[str] = mapped_column(String, ForeignKey("memory_check_runs.id", ondelete="CASCADE"), nullable=False)
    evaluation_id: Mapped[str] = mapped_column(String, nullable=False)
    check_id: Mapped[str] = mapped_column(String, nullable=False)
    arm: Mapped[str] = mapped_column(String, nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    proposal_ids: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="running")
    rules_fingerprint: Mapped[str | None] = mapped_column(String, nullable=True)
    overlay_fingerprint: Mapped[str | None] = mapped_column(String, nullable=True)
    detail: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    cost_usd: Mapped[float] = mapped_column(Float, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("arm IN ('baseline', 'candidate')", name="ck_memory_check_attempts_arm"),
        CheckConstraint("status IN ('running', 'passed', 'failed', 'error')", name="ck_memory_check_attempts_status"),
        Index("idx_memory_check_attempts_run", "run_id", "ordinal"),
        Index(
            "uq_memory_check_attempts_live_position",
            "run_id",
            "ordinal",
            unique=True,
            postgresql_where=text("status IN ('running', 'passed', 'failed')"),
        ),
    )
