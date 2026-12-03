from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base
from src.models.brain_testing import TestRunTagged


class ImprovementProposal(TestRunTagged, Base):
    __tablename__ = "improvement_proposals"
    mirrored_from: Mapped[str | None] = mapped_column(String, nullable=True)

    id: Mapped[str] = mapped_column(String, primary_key=True)
    target_kind: Mapped[str] = mapped_column(String, nullable=False, server_default="memory")
    action: Mapped[str] = mapped_column(String, nullable=False)
    target_id: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False)
    subject: Mapped[str] = mapped_column(String, nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    support_distinct_users: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    directive_findings: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    policy_decision: Mapped[str | None] = mapped_column(String, nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        Index("idx_improvement_proposals_status_created", "status", "created_at"),
        Index("idx_improvement_proposals_target", "target_id"),
        Index(
            "idx_improvement_proposals_retire_decision",
            text("(payload ->> 'decision_id')"),
            postgresql_where=text("target_kind = 'memory' AND action = 'retire'"),
        ),
        Index(
            "idx_improvement_proposals_conflict_items",
            text("(payload -> 'conflict_item_ids')"),
            postgresql_using="gin",
            postgresql_where=text("target_kind = 'memory'"),
        ),
        Index(
            "uq_improvement_proposals_open_data_request",
            text("(payload ->> 'request_key')"),
            unique=True,
            postgresql_where=text(
                "target_kind = 'data_request' AND status IN ('drafted', 'evaluating', 'unverified', 'verified')"
            ),
        ),
    )


class ImprovementProposalEvidence(TestRunTagged, Base):
    __tablename__ = "improvement_proposal_evidence"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    proposal_id: Mapped[str] = mapped_column(
        String, ForeignKey("improvement_proposals.id", ondelete="CASCADE"), nullable=False
    )
    evidence_kind: Mapped[str] = mapped_column(String, nullable=False)
    evidence_key: Mapped[str] = mapped_column(String, nullable=False)
    source: Mapped[str | None] = mapped_column(String, nullable=True)
    thread_id: Mapped[str | None] = mapped_column(String, nullable=True)
    user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    signal_kind: Mapped[str | None] = mapped_column(String, nullable=True)
    statement: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    evidence_quote: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    conversation_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    legacy_item_id: Mapped[str | None] = mapped_column(String, nullable=True)
    confirmed_by_user: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    approved_upstream: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    kept_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    kept_subject: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("proposal_id", "evidence_key", name="uq_improvement_proposal_evidence_key"),
        Index("idx_improvement_proposal_evidence_thread", "source", "thread_id"),
    )
