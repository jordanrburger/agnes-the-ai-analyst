from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class SessionTopicFinding(Base):
    __tablename__ = "session_topic_findings"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    node_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("session_taxonomy_nodes.id", ondelete="CASCADE"), nullable=True
    )
    agent_id: Mapped[str | None] = mapped_column(String, ForeignKey("agents.id", ondelete="CASCADE"), nullable=True)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    window_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    evidence: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    status: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'open'"))
    proposal_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("improvement_proposals.id", ondelete="SET NULL"), nullable=True
    )
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    dismissed_by: Mapped[str | None] = mapped_column(String, nullable=True)
    routing: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    qualification: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "kind IN ('low_success', 'recurring_missing_knowledge', 'repeated_teaching', 'agent_low_success')",
            name="ck_session_topic_findings_kind",
        ),
        CheckConstraint(
            "status IN ('open', 'acted', 'dismissed', 'resolved')", name="ck_session_topic_findings_status"
        ),
        CheckConstraint("(node_id IS NULL) <> (agent_id IS NULL)", name="ck_session_topic_findings_subject"),
        CheckConstraint(
            "(kind = 'agent_low_success') = (agent_id IS NOT NULL)", name="ck_session_topic_findings_agent_kind"
        ),
        Index(
            "ux_session_topic_findings_open",
            "node_id",
            "kind",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
        Index("ix_session_topic_findings_node_kind", "node_id", "kind", "detected_at"),
        Index("ix_session_topic_findings_status", "status", "kind"),
        Index(
            "ux_session_topic_findings_agent_open",
            "agent_id",
            "kind",
            unique=True,
            postgresql_where=text("status = 'open' AND agent_id IS NOT NULL"),
        ),
        Index("ix_session_topic_findings_agent_kind", "agent_id", "kind", "detected_at"),
    )
