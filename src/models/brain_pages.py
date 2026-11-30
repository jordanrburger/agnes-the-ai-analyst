from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, Float, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy import text as sql_text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

_NOW = sql_text("CURRENT_TIMESTAMP")


class BrainArea(Base):
    __tablename__ = "brain_areas"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    slug: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String, nullable=False)
    audience_key: Mapped[str] = mapped_column(String, nullable=False)
    artifact_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW, nullable=False)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (Index("ix_brain_areas_artifact_id", "artifact_id"),)


class BrainTopic(Base):
    __tablename__ = "brain_topics"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    area_slug: Mapped[str] = mapped_column(String, nullable=False)
    slug: Mapped[str] = mapped_column(String, nullable=False)
    title: Mapped[str] = mapped_column(String, nullable=False)
    artifact_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW, nullable=False)
    moved_to_topic_id: Mapped[str | None] = mapped_column(String, nullable=True)
    intended_area: Mapped[str | None] = mapped_column(String, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("area_slug", "slug", name="uq_brain_topics_area_slug"),
        Index("ix_brain_topics_artifact_id", "artifact_id"),
    )


class BrainAssignment(Base):
    __tablename__ = "brain_assignments"

    audience_key: Mapped[str] = mapped_column(String, primary_key=True)
    item_id: Mapped[str] = mapped_column(String, primary_key=True)
    topic_id: Mapped[str] = mapped_column(String, ForeignKey("brain_topics.id"), nullable=False)
    section_key: Mapped[str] = mapped_column(String, nullable=False)
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW, nullable=False)

    __table_args__ = (Index("ix_brain_assignments_topic_id", "topic_id"),)


class BrainRestructure(Base):
    __tablename__ = "brain_restructures"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    from_ids: Mapped[Any] = mapped_column(JSONB, nullable=False)
    to_ids: Mapped[Any] = mapped_column(JSONB, nullable=False)
    previous: Mapped[Any] = mapped_column(JSONB, server_default=sql_text("'{}'::jsonb"), nullable=False)
    reason: Mapped[str] = mapped_column(String, nullable=False)
    requested_by_thread_id: Mapped[str | None] = mapped_column(String, nullable=True)
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW, nullable=False)
    reverted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (CheckConstraint("kind in ('rename','split','merge','move')", name="ck_brain_restructures_kind"),)


class BrainCommentLink(Base):
    __tablename__ = "brain_comment_links"

    thread_id: Mapped[str] = mapped_column(String, primary_key=True)
    artifact_id: Mapped[str] = mapped_column(String, nullable=False)
    page_id: Mapped[str] = mapped_column(String, nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    item_id: Mapped[str | None] = mapped_column(String, nullable=True)
    signal_id: Mapped[str | None] = mapped_column(String, nullable=True)
    state: Mapped[str] = mapped_column(String, server_default="open", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW, nullable=False)
    replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    arranged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "kind in ('pending','correction','new_knowledge','structure','none')", name="ck_brain_comment_links_kind"
        ),
        CheckConstraint("state in ('open','replied')", name="ck_brain_comment_links_state"),
        Index("ix_brain_comment_links_state_created", "state", "created_at"),
        Index("ix_brain_comment_links_page_id", "page_id"),
    )


class BrainConflictComment(Base):
    __tablename__ = "brain_conflict_comments"

    proposal_id: Mapped[str] = mapped_column(String, primary_key=True)
    thread_id: Mapped[str] = mapped_column(String, nullable=False)
    artifact_id: Mapped[str] = mapped_column(String, nullable=False)
    item_id: Mapped[str] = mapped_column(String, nullable=False)
    state: Mapped[str] = mapped_column(String, server_default="open", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW, nullable=False)
    replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("state in ('open','replied')", name="ck_brain_conflict_comments_state"),
        Index("ix_brain_conflict_comments_state", "state"),
    )


class BrainPageState(Base):
    __tablename__ = "brain_page_state"

    page_id: Mapped[str] = mapped_column(String, primary_key=True)
    statements_hash: Mapped[str] = mapped_column(String, nullable=False)
    published_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    sentences: Mapped[Any] = mapped_column(JSONB, server_default=sql_text("'{}'::jsonb"), nullable=False)


class BrainCommentLinkItem(Base):
    __tablename__ = "brain_comment_link_items"

    thread_id: Mapped[str] = mapped_column(
        String, ForeignKey("brain_comment_links.thread_id", ondelete="CASCADE"), primary_key=True
    )
    item_id: Mapped[str] = mapped_column(String, primary_key=True)
    signal_id: Mapped[str | None] = mapped_column(String, nullable=True)
    outcome: Mapped[str | None] = mapped_column(String, nullable=True)


class BrainAuditRun(Base):
    __tablename__ = "brain_audit_runs"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    model: Mapped[str] = mapped_column(String, nullable=False)
    pages: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    pages_with_findings: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    claims: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    unsupported: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    dropped: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    blended: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    failed: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    error_rate: Mapped[float | None] = mapped_column(Float, nullable=True)


class BrainPageAudit(Base):
    __tablename__ = "brain_page_audits"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    run_id: Mapped[str] = mapped_column(String, ForeignKey("brain_audit_runs.id"), nullable=False)
    artifact_id: Mapped[str] = mapped_column(String, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    findings: Mapped[Any] = mapped_column(JSONB, nullable=False)
    claims: Mapped[int] = mapped_column(Integer, nullable=False)
    problems: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=_NOW, nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (Index("ix_brain_page_audits_artifact_open", "artifact_id", "resolved_at"),)
