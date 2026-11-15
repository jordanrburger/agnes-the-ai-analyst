from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class JobDescription(Base):
    __tablename__ = "job_descriptions"

    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    text: Mapped[str] = mapped_column(Text, nullable=False, server_default=sql_text("''"))
    responsibilities: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=sql_text("'[]'::jsonb")
    )
    help_counts_hidden: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=sql_text("now()")
    )


class HelpRecord(Base):
    __tablename__ = "help_records"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    helper_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    helped_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    agent_id: Mapped[str] = mapped_column(String, ForeignKey("agents.id", ondelete="CASCADE"), nullable=False)
    session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    run_id: Mapped[str | None] = mapped_column(String, nullable=True)
    what: Mapped[str] = mapped_column(String(120), nullable=False)
    ref: Mapped[str | None] = mapped_column(String(500), nullable=True)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=sql_text("'recorded'"))
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=sql_text("now()")
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    capability_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("capabilities.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        CheckConstraint("state IN ('recorded', 'confirmed', 'declined', 'hidden')", name="ck_help_records_state"),
        Index("ix_help_records_helped_recorded", "helped_user_id", "recorded_at"),
        Index("ix_help_records_helper_state", "helper_user_id", "state", "recorded_at"),
        Index("ix_help_records_session", "session_id"),
    )


class DirectoryCorrection(Base):
    __tablename__ = "directory_corrections"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    reporter_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    about_email: Mapped[str] = mapped_column(String, nullable=False)
    field: Mapped[str] = mapped_column(String, nullable=False)
    proposed: Mapped[str] = mapped_column(String(200), nullable=False)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=sql_text("'open'"))
    decided_by: Mapped[str | None] = mapped_column(String, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmed_by: Mapped[str | None] = mapped_column(String, nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=sql_text("now()")
    )

    __table_args__ = (
        CheckConstraint(
            "field IN ('manager', 'unit', 'title', 'name', 'other')", name="ck_directory_corrections_field"
        ),
        CheckConstraint("state IN ('open', 'applied', 'declined')", name="ck_directory_corrections_state"),
        Index("ix_directory_corrections_state_created", "state", "created_at"),
        Index("ix_directory_corrections_reporter_created", "reporter_user_id", "created_at"),
        Index(
            "uq_directory_corrections_open",
            "reporter_user_id",
            "about_email",
            "field",
            "proposed",
            unique=True,
            postgresql_where=sql_text("state = 'open'"),
        ),
    )


class AgentUnit(Base):
    __tablename__ = "agent_units"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    lead_agent_id: Mapped[str] = mapped_column(
        String, ForeignKey("agents.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    created_by_user_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=sql_text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=sql_text("now()")
    )

    __table_args__ = (CheckConstraint("char_length(btrim(name)) BETWEEN 1 AND 80", name="ck_agent_units_name"),)


class AgentResponsibility(Base):
    __tablename__ = "agent_responsibilities"

    agent_id: Mapped[str] = mapped_column(String, ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    text: Mapped[str] = mapped_column(String(300), nullable=False)
    proposed_by: Mapped[str | None] = mapped_column(String, nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("char_length(btrim(text)) BETWEEN 1 AND 300", name="ck_agent_responsibilities_text"),
    )


class Capability(Base):
    __tablename__ = "capabilities"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    holder_kind: Mapped[str] = mapped_column(String, nullable=False)
    holder_id: Mapped[str] = mapped_column(String, nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    topic_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("session_taxonomy_nodes.id", ondelete="SET NULL"), nullable=True
    )
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=sql_text("'declared'"))
    confirmed_by_holder_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_evidence_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    proposal_evidence_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sql_text("0"))
    created_by_user_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=sql_text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=sql_text("now()")
    )

    __table_args__ = (
        CheckConstraint("holder_kind IN ('person', 'agent')", name="ck_capabilities_holder_kind"),
        CheckConstraint(
            "state IN ('proposed', 'declared', 'confirmed', 'stale', 'retired', 'dismissed')",
            name="ck_capabilities_state",
        ),
        Index("ix_capabilities_holder", "holder_kind", "holder_id", "state"),
        Index("ix_capabilities_topic", "topic_id"),
        Index(
            "ux_capabilities_active_name",
            "holder_kind",
            "holder_id",
            sql_text("lower(name)"),
            unique=True,
            postgresql_where=sql_text("state IN ('proposed', 'declared', 'confirmed', 'stale')"),
        ),
    )


class CapabilityEvidence(Base):
    __tablename__ = "capability_evidence"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    evidence_key: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    capability_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("capabilities.id", ondelete="SET NULL"), nullable=True
    )
    holder_kind: Mapped[str] = mapped_column(String, nullable=False)
    holder_id: Mapped[str] = mapped_column(String, nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    ref: Mapped[str] = mapped_column(String(200), nullable=False)
    receiver_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    receiver_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    receiver_declined_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    topic_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("session_taxonomy_nodes.id", ondelete="SET NULL"), nullable=True
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=sql_text("now()")
    )

    __table_args__ = (
        CheckConstraint(
            "kind IN ('help_recorded', 'artifact_shared', 'question_answered', 'delegation_served', "
            "'agent_task_delivered', 'memory_taught', 'certification_resolved', 'channel_answer')",
            name="ck_capability_evidence_kind",
        ),
        CheckConstraint(
            "(receiver_confirmed_at IS NULL) <> (receiver_declined_at IS NULL)",
            name="ck_capability_evidence_answer",
        ),
        Index("ix_capability_evidence_holder", "holder_kind", "holder_id", "receiver_confirmed_at"),
        Index("ix_capability_evidence_capability", "capability_id"),
        Index("ix_capability_evidence_receiver", "receiver_user_id", "created_at"),
    )


class CapabilityEvidenceAsk(Base):
    __tablename__ = "capability_evidence_asks"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    evidence_key: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    receiver_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    holder_kind: Mapped[str] = mapped_column(String, nullable=False)
    holder_id: Mapped[str] = mapped_column(String, nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    ref: Mapped[str] = mapped_column(String(200), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    thread_id: Mapped[str | None] = mapped_column(String, nullable=True)
    asked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=sql_text("now()")
    )

    __table_args__ = (Index("ix_capability_evidence_asks_receiver", "receiver_user_id", "asked_at"),)
