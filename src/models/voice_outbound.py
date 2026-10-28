from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

OUTBOUND_STATES = (
    "intent",
    "submitting",
    "placement_unknown",
    "queued",
    "ringing",
    "in_progress",
    "stop_pending",
    "ended",
    "result_pending",
    "done",
    "failed",
    "cancelled",
)
OUTBOUND_TERMINAL_STATES = ("done", "failed", "cancelled")
OUTBOUND_LANGUAGES = ("cs", "en")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _opt_ts() -> Mapped[datetime | None]:
    return mapped_column(DateTime(timezone=True), nullable=True)


class VoiceOutboundCall(Base):
    __tablename__ = "voice_outbound_calls"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    correlation_id: Mapped[str] = mapped_column(String, nullable=False)
    root_run_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("workflow_runs.id", ondelete="SET NULL"), nullable=True
    )
    run_id: Mapped[str] = mapped_column(String, nullable=False)
    step_run_id: Mapped[str] = mapped_column(String, nullable=False)
    invocation_id: Mapped[str] = mapped_column(String, nullable=False)
    invocation_key: Mapped[str] = mapped_column(String, nullable=False)
    reservation_id: Mapped[str | None] = mapped_column(String, nullable=True)
    owner_user_id: Mapped[str] = mapped_column(String, nullable=False)
    agent_id: Mapped[str] = mapped_column(String, nullable=False)
    to_e164: Mapped[str] = mapped_column(String, nullable=False)
    caller_id: Mapped[str] = mapped_column(String, nullable=False)
    brief: Mapped[str] = mapped_column(Text, nullable=False)
    questions: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    language: Mapped[str] = mapped_column(String, nullable=False)
    payload_digest: Mapped[str] = mapped_column(String, nullable=False)
    plan: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=sql_text("'intent'"))
    counts_toward_cap: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("true"))
    stop_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    model_attempts_started: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sql_text("0"))
    model_attempts_finished: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sql_text("0"))
    model_last_started_at: Mapped[datetime | None] = _opt_ts()
    provider_status: Mapped[str | None] = mapped_column(String, nullable=True)
    twilio_call_sid: Mapped[str | None] = mapped_column(String, nullable=True)
    voice_call_id: Mapped[str | None] = mapped_column(String, nullable=True)
    transcript_session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    call_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    conversation_limit_s: Mapped[int] = mapped_column(Integer, nullable=False)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    gemini_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(14, 6), nullable=True)
    twilio_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 6), nullable=True)
    twilio_currency: Mapped[str | None] = mapped_column(String, nullable=True)
    summary_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(14, 6), nullable=True)
    reserved_usd: Mapped[Decimal | None] = mapped_column(Numeric(14, 6), nullable=True)
    cost_final: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    cost_settled_at: Mapped[datetime | None] = _opt_ts()
    placement_deadline_at: Mapped[datetime | None] = _opt_ts()
    conversation_deadline_at: Mapped[datetime | None] = _opt_ts()
    post_processing_deadline_at: Mapped[datetime | None] = _opt_ts()
    cancel_requested_at: Mapped[datetime | None] = _opt_ts()
    hangup_confirmed_at: Mapped[datetime | None] = _opt_ts()
    result_job_enqueued_at: Mapped[datetime | None] = _opt_ts()
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=sql_text("CURRENT_TIMESTAMP")
    )
    submitted_at: Mapped[datetime | None] = _opt_ts()
    answered_at: Mapped[datetime | None] = _opt_ts()
    ended_at: Mapped[datetime | None] = _opt_ts()
    result_at: Mapped[datetime | None] = _opt_ts()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=sql_text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        CheckConstraint(_in("state", OUTBOUND_STATES), name="ck_voice_outbound_calls_state"),
        CheckConstraint(_in("language", OUTBOUND_LANGUAGES), name="ck_voice_outbound_calls_language"),
        UniqueConstraint("correlation_id", name="uq_voice_outbound_calls_correlation"),
        UniqueConstraint("invocation_id", name="uq_voice_outbound_calls_invocation"),
        UniqueConstraint("root_run_id", "invocation_key", name="uq_voice_outbound_calls_root_key"),
        UniqueConstraint("twilio_call_sid", name="uq_voice_outbound_calls_sid"),
        Index("ix_voice_outbound_calls_created", "created_at"),
        Index(
            "ix_voice_outbound_calls_open",
            "state",
            "updated_at",
            postgresql_where=sql_text("state <> 'done' AND state <> 'failed' AND state <> 'cancelled'"),
        ),
        Index("ix_voice_outbound_calls_voice_call", "voice_call_id"),
    )
