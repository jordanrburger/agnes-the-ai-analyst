from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

TASK_STATES: tuple[str, ...] = ("queued", "running", "waiting_for_answer", "done", "failed", "cancelled")


class AgentTask(Base):
    __tablename__ = "agent_tasks"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    agent_id: Mapped[str] = mapped_column(String, ForeignKey("agents.id", ondelete="CASCADE"), nullable=False)
    owner_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    subject_id: Mapped[str] = mapped_column(String(200), nullable=False)
    subject_label: Mapped[str] = mapped_column(String, nullable=False)
    topic_session_id: Mapped[str] = mapped_column(String, nullable=False)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'queued'"))
    origin_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    resume_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    arrived_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    failures: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    dispatch_generation: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    result_message_id: Mapped[str | None] = mapped_column(String, nullable=True)
    end_code: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    outside_origin: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "state IN ('queued', 'running', 'waiting_for_answer', 'done', 'failed', 'cancelled')",
            name="ck_agent_tasks_state",
        ),
        Index(
            "uq_agent_tasks_open_subject",
            "agent_id",
            "subject_id",
            unique=True,
            postgresql_where=text("state IN ('queued', 'running', 'waiting_for_answer')"),
        ),
        Index("uq_agent_tasks_one_running", "agent_id", unique=True, postgresql_where=text("state = 'running'")),
        Index("uq_agent_tasks_result_message", "result_message_id", unique=True),
        Index(
            "ix_agent_tasks_sweep",
            "state",
            "next_attempt_at",
            postgresql_where=text("state IN ('queued', 'running')"),
        ),
        Index("ix_agent_tasks_topic", "topic_session_id"),
        Index("ix_agent_tasks_agent_subject", "agent_id", "subject_id", "created_at"),
    )


class AgentTaskRun(Base):
    __tablename__ = "agent_task_runs"

    run_id: Mapped[str] = mapped_column(String, primary_key=True)
    task_id: Mapped[str] = mapped_column(String, ForeignKey("agent_tasks.id", ondelete="CASCADE"), nullable=False)
    generation: Mapped[int] = mapped_column(Integer, nullable=False)
    bound_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    yielded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    yield_kind: Mapped[str | None] = mapped_column(String, nullable=True)
    yield_receipt: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("task_id", "generation", name="uq_agent_task_runs_generation"),
        CheckConstraint("yield_kind IS NULL OR yield_kind IN ('ask', 'deliver', 'wait')", name="ck_agent_task_runs_yield"),
    )
