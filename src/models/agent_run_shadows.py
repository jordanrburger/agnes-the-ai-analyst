from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class AgentRunShadow(Base):
    __tablename__ = "agent_run_shadows"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    comparison_id: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    agent_id: Mapped[str] = mapped_column(String, ForeignKey("agents.id", ondelete="CASCADE"), nullable=False)
    session_id: Mapped[str] = mapped_column(String, nullable=False)
    turn_id: Mapped[str] = mapped_column(String, nullable=False)
    job_id: Mapped[str | None] = mapped_column(String, nullable=True)
    origin: Mapped[str | None] = mapped_column(String, nullable=True)
    real_model: Mapped[str] = mapped_column(String, nullable=False)
    real_llm_calls: Mapped[int] = mapped_column(Integer, nullable=False)
    real_tool_calls: Mapped[int] = mapped_column(Integer, nullable=False)
    real_input_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False)
    real_output_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False)
    real_cache_read_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False)
    real_cache_creation_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False)
    real_cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    real_duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    arm: Mapped[str] = mapped_column(String, nullable=False)
    executor_model: Mapped[str] = mapped_column(String, nullable=False)
    reviewer_model: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False)
    stop_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    llm_calls: Mapped[int] = mapped_column(Integer, nullable=False)
    tool_calls: Mapped[int] = mapped_column(Integer, nullable=False)
    write_attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    input_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False)
    output_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False)
    cache_read_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False)
    cache_creation_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False)
    executor_cost_usd: Mapped[float] = mapped_column(Float, nullable=False)
    review_cost_usd: Mapped[float] = mapped_column(Float, nullable=False)
    judge_cost_usd: Mapped[float] = mapped_column(Float, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    review_duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    reviews: Mapped[int] = mapped_column(Integer, nullable=False)
    revised: Mapped[bool] = mapped_column(Boolean, nullable=False)
    review_verdicts: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    judge_model: Mapped[str | None] = mapped_column(String, nullable=True)
    judge_verdict: Mapped[str | None] = mapped_column(String, nullable=True)
    judge_reasons: Mapped[str | None] = mapped_column(Text, nullable=True)
    answer: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint("status IN ('completed', 'stopped', 'failed')", name="ck_agent_run_shadows_status"),
        CheckConstraint(
            "judge_verdict IS NULL OR judge_verdict IN "
            "('same', 'both_supported', 'real_better', 'shadow_better', 'neither')",
            name="ck_agent_run_shadows_judge_verdict",
        ),
        Index("idx_agent_run_shadows_created", "created_at"),
        Index("idx_agent_run_shadows_agent_created", "agent_id", "created_at"),
        Index("idx_agent_run_shadows_turn", "turn_id"),
        Index("idx_agent_run_shadows_session", "session_id"),
    )
