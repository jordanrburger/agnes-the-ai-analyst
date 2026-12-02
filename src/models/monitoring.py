from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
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


class MonitoringSet(Base):
    __tablename__ = "monitoring_sets"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    owner_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    scope: Mapped[str] = mapped_column(String, nullable=False)
    group_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    context: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    cadence: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    config_revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    next_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    current_evaluation_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        CheckConstraint("scope IN ('personal', 'shared')", name="ck_monitoring_sets_scope"),
        CheckConstraint("config_revision > 0", name="ck_monitoring_sets_revision"),
        CheckConstraint(
            "jsonb_typeof(group_ids) = 'array' AND ((scope = 'personal' AND jsonb_array_length(group_ids) = 0) "
            "OR (scope = 'shared' AND jsonb_array_length(group_ids) > 0))",
            name="ck_monitoring_sets_audience",
        ),
        Index("ix_monitoring_sets_owner", "owner_user_id"),
        Index("ix_monitoring_sets_due", "next_due_at", postgresql_where=text("enabled")),
    )


class MonitoringIndicator(Base):
    __tablename__ = "monitoring_indicators"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    set_id: Mapped[str] = mapped_column(String, ForeignKey("monitoring_sets.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    source: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    config_revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (Index("ix_monitoring_indicators_set", "set_id", "position"),)


class MonitoringSelection(Base):
    __tablename__ = "monitoring_selections"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    set_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("monitoring_sets.id", ondelete="CASCADE"), nullable=True
    )
    indicator_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("monitoring_indicators.id", ondelete="CASCADE"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        CheckConstraint("num_nonnulls(set_id, indicator_id) = 1", name="ck_monitoring_selections_target"),
        UniqueConstraint("user_id", "set_id", name="uq_monitoring_selections_set"),
        UniqueConstraint("user_id", "indicator_id", name="uq_monitoring_selections_indicator"),
    )


class MonitoringEvaluation(Base):
    __tablename__ = "monitoring_evaluations"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    set_id: Mapped[str] = mapped_column(String, ForeignKey("monitoring_sets.id", ondelete="CASCADE"), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    config_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    trigger: Mapped[str] = mapped_column(String, nullable=False)
    requested_by: Mapped[str | None] = mapped_column(String, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False)
    attempt_token: Mapped[str | None] = mapped_column(String, nullable=True)
    job_id: Mapped[str | None] = mapped_column(String, nullable=True)
    session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    authority_proof: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("set_id", "sequence", name="uq_monitoring_evaluations_sequence"),
        UniqueConstraint("set_id", "idempotency_key", name="uq_monitoring_evaluations_request"),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'superseded', 'cancelled')",
            name="ck_monitoring_evaluations_status",
        ),
        Index(
            "uq_monitoring_evaluations_active",
            "set_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
        Index("ix_monitoring_evaluations_set_created", "set_id", "created_at"),
    )


class MonitoringEvaluationRequest(Base):
    __tablename__ = "monitoring_evaluation_requests"

    set_id: Mapped[str] = mapped_column(String, ForeignKey("monitoring_sets.id", ondelete="CASCADE"), primary_key=True)
    request_key: Mapped[str] = mapped_column(String, primary_key=True)
    evaluation_id: Mapped[str] = mapped_column(
        String, ForeignKey("monitoring_evaluations.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class MonitoringFinding(Base):
    __tablename__ = "monitoring_findings"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    set_id: Mapped[str] = mapped_column(String, ForeignKey("monitoring_sets.id", ondelete="CASCADE"), nullable=False)
    indicator_id: Mapped[str] = mapped_column(
        String, ForeignKey("monitoring_indicators.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    evaluation_id: Mapped[str] = mapped_column(
        String, ForeignKey("monitoring_evaluations.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    attention_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    headline: Mapped[str] = mapped_column(Text, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(String, nullable=False)
    evidence: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("status IN ('open', 'resolved')", name="ck_monitoring_findings_status"),
        CheckConstraint("version > 0 AND attention_revision > 0", name="ck_monitoring_findings_revisions"),
        Index("ix_monitoring_findings_set", "set_id"),
    )


class MonitoringFindingState(Base):
    __tablename__ = "monitoring_finding_states"

    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    finding_id: Mapped[str] = mapped_column(
        String, ForeignKey("monitoring_findings.id", ondelete="CASCADE"), primary_key=True
    )
    acknowledged_revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    snoozed_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    snoozed_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class MonitoringDeliveryReceipt(Base):
    __tablename__ = "monitoring_delivery_receipts"

    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    client_id: Mapped[str] = mapped_column(String, primary_key=True)
    finding_id: Mapped[str] = mapped_column(
        String, ForeignKey("monitoring_findings.id", ondelete="CASCADE"), primary_key=True
    )
    attention_revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    delivered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
