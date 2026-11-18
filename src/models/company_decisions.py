from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Index, PrimaryKeyConstraint, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class CompanyDecision(Base):
    __tablename__ = "company_decisions"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    statement: Mapped[str] = mapped_column(Text, nullable=False)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    domain_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("memory_domains.id", ondelete="RESTRICT"), nullable=True
    )
    status: Mapped[str] = mapped_column(String, nullable=False)
    decided_by_user_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    decided_by_name: Mapped[str] = mapped_column(Text, nullable=False)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_by: Mapped[str | None] = mapped_column(String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_by: Mapped[str | None] = mapped_column(String, nullable=True)
    reject_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    supersedes_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("company_decisions.id", ondelete="SET NULL"), nullable=True
    )
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retired_by: Mapped[str | None] = mapped_column(String, nullable=True)
    retire_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    review_by: Mapped[date | None] = mapped_column(Date, nullable=True)
    reaffirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reaffirmed_by: Mapped[str | None] = mapped_column(String, nullable=True)
    request_id: Mapped[str | None] = mapped_column(String, nullable=True)
    question_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_refs: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'active', 'superseded', 'retired', 'rejected')",
            name="ck_company_decisions_status",
        ),
        Index("ix_company_decisions_domain_status", "domain_id", "status"),
        Index("ix_company_decisions_question_key", "question_key"),
        Index(
            "uq_company_decisions_one_successor",
            "supersedes_id",
            unique=True,
            postgresql_where=text("supersedes_id IS NOT NULL AND status <> 'rejected'"),
        ),
    )


class CompanyDecisionUsage(Base):
    __tablename__ = "company_decision_usage"

    source: Mapped[str] = mapped_column(String, nullable=False)
    thread_id: Mapped[str] = mapped_column(String, nullable=False)
    decision_id: Mapped[str] = mapped_column(
        String, ForeignKey("company_decisions.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String, nullable=False)
    user_id: Mapped[str] = mapped_column(String, nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        PrimaryKeyConstraint("source", "thread_id", "decision_id", "kind", "user_id", name="pk_company_decision_usage"),
        CheckConstraint("kind IN ('delivered', 'retrieved')", name="ck_company_decision_usage_kind"),
        Index("idx_company_decision_usage_decision_seen", "decision_id", "last_seen_at"),
    )


class DecisionRequest(Base):
    __tablename__ = "decision_requests"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    question_key: Mapped[str] = mapped_column(Text, nullable=False)
    context: Mapped[str | None] = mapped_column(Text, nullable=True)
    readings: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    domain_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("memory_domains.id", ondelete="RESTRICT"), nullable=True
    )
    origin: Mapped[str] = mapped_column(String, nullable=False)
    origin_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False)
    pending_decision_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("company_decisions.id", ondelete="SET NULL"), nullable=True
    )
    requested_by: Mapped[str | None] = mapped_column(String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    requested_via: Mapped[str] = mapped_column(String, nullable=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("company_decisions.id", ondelete="SET NULL"), nullable=True
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    linked_by: Mapped[str | None] = mapped_column(String, nullable=True)
    closed_by: Mapped[str | None] = mapped_column(String, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    close_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    escalated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    passed_by: Mapped[str | None] = mapped_column(
        String, ForeignKey("users.id", ondelete="SET NULL", name="fk_decision_requests_passed_by_users"), nullable=True
    )
    passed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'open', 'decided', 'declined', 'withdrawn')", name="ck_decision_requests_status"
        ),
        CheckConstraint(
            "origin IN ('open_question', 'memory_conflict', 'decision_review', 'person', 'agent')",
            name="ck_decision_requests_origin",
        ),
        CheckConstraint("requested_via IN ('web', 'cli', 'mcp', 'chat')", name="ck_decision_requests_via"),
        Index("ix_decision_requests_domain_status", "domain_id", "status"),
        Index("ix_decision_requests_requested_by", "requested_by"),
        Index(
            "uq_decision_requests_open_key",
            "question_key",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
    )


class DecisionRequestVote(Base):
    __tablename__ = "decision_request_votes"

    request_id: Mapped[str] = mapped_column(
        String, ForeignKey("decision_requests.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[str] = mapped_column(String, nullable=False)
    via: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        PrimaryKeyConstraint("request_id", "user_id", name="pk_decision_request_votes"),
        Index("ix_decision_request_votes_user", "user_id"),
    )
