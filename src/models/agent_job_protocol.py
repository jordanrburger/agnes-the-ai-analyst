from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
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
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class AgentJobBinding(Base):
    __tablename__ = "agent_job_bindings"

    job_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("jobs.id", ondelete="CASCADE", name="fk_agent_job_bindings_job"),
        primary_key=True,
    )
    run_id: Mapped[str | None] = mapped_column(String, nullable=True)
    chat_id: Mapped[str | None] = mapped_column(String, nullable=True)
    turn_id: Mapped[str | None] = mapped_column(String, nullable=True)
    generation: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    state: Mapped[str] = mapped_column(String, server_default=text("'not_started'"), nullable=False)
    owner_gateway: Mapped[str | None] = mapped_column(String, nullable=True)
    owner_lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_token: Mapped[str | None] = mapped_column(String, nullable=True)
    outcome: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "state IN ('not_started', 'dispatching', 'running', 'terminal')",
            name="ck_agent_job_bindings_state",
        ),
        CheckConstraint(
            "outcome IS NULL OR outcome IN ('done', 'failed', 'unknown')",
            name="ck_agent_job_bindings_outcome",
        ),
        Index("idx_agent_job_bindings_chat_state", "chat_id", "state"),
        Index("idx_agent_job_bindings_state_lease", "state", "owner_lease_expires_at"),
        Index(
            "uq_agent_job_bindings_turn",
            "chat_id",
            "turn_id",
            unique=True,
            postgresql_where=text("turn_id IS NOT NULL"),
        ),
    )


class AgentTurnOutcome(Base):
    __tablename__ = "agent_turn_outcomes"

    chat_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("chat_sessions.id", ondelete="CASCADE", name="fk_agent_turn_outcomes_chat"),
        primary_key=True,
    )
    turn_id: Mapped[str] = mapped_column(String, primary_key=True)
    job_id: Mapped[str] = mapped_column(String, nullable=False)
    generation: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_kind: Mapped[str | None] = mapped_column(String, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    unattended_denials: Mapped[int | None] = mapped_column(Integer, nullable=True)
    unattended_denied_tool: Mapped[str | None] = mapped_column(String, nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        CheckConstraint("kind IN ('final', 'interrupted', 'error')", name="ck_agent_turn_outcomes_kind"),
        Index("idx_agent_turn_outcomes_job", "job_id"),
    )


class AgentJobDelivery(Base):
    __tablename__ = "agent_job_deliveries"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    job_id: Mapped[str] = mapped_column(String, nullable=False)
    event_id: Mapped[str] = mapped_column(String, nullable=False)
    destination_type: Mapped[str] = mapped_column(String, nullable=False)
    destination_id: Mapped[str] = mapped_column(String, nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String, server_default=text("'pending'"), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claim_token: Mapped[str | None] = mapped_column(String, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "destination_type IN ('webhook', 'watch_relay', 'background_topic')", name="ck_agent_job_deliveries_destination_type"
        ),
        CheckConstraint("status IN ('pending', 'delivered', 'dead')", name="ck_agent_job_deliveries_status"),
        UniqueConstraint("event_id", "destination_type", "destination_id", name="uq_agent_job_deliveries_event"),
        Index("idx_agent_job_deliveries_due", "status", "next_attempt_at"),
        Index("idx_agent_job_deliveries_job", "job_id"),
    )
