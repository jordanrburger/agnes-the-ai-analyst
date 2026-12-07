from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    PrimaryKeyConstraint,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base
from src.models.brain_testing import TestRunTagged


class MemoryItem(TestRunTagged, Base):
    __tablename__ = "memory_items"
    mirrored_from: Mapped[str | None] = mapped_column(String, nullable=True)

    id: Mapped[str] = mapped_column(String, primary_key=True)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="active")
    current_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    provenance: Mapped[str] = mapped_column(String, nullable=False)
    verification: Mapped[str] = mapped_column(String, nullable=False, server_default="unverified")
    legacy_required: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retired_by: Mapped[str | None] = mapped_column(String, nullable=True)
    retired_note: Mapped[str | None] = mapped_column(String, nullable=True)
    retired_by_proposal_id: Mapped[str | None] = mapped_column(String, nullable=True)
    recheck_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    scope_kind: Mapped[str] = mapped_column(String, nullable=False, server_default="all")
    scope_group_id: Mapped[str | None] = mapped_column(String, nullable=True)
    scope_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    scope_agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    replaces_item_id: Mapped[str | None] = mapped_column(String, nullable=True)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    shared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    auto_applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source_kind: Mapped[str | None] = mapped_column(String, nullable=True)
    source_ref: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    private_source_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    shadow_of: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        Index("idx_memory_items_status", "status"),
        Index(
            "ix_memory_items_shadow_of",
            "shadow_of",
            "test_run_id",
            postgresql_where=text("shadow_of IS NOT NULL"),
        ),
        Index("idx_memory_items_replaces", "replaces_item_id"),
        Index("idx_memory_items_scope", "scope_kind", "scope_group_id"),
        Index(
            "idx_memory_items_scope_owner",
            "scope_user_id",
            "scope_agent_id",
            postgresql_where=text("scope_kind <> 'all' AND scope_kind <> 'group'"),
        ),
    )


class MemoryItemRevision(TestRunTagged, Base):
    __tablename__ = "memory_item_revisions"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    item_id: Mapped[str] = mapped_column(String, ForeignKey("memory_items.id", ondelete="CASCADE"), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String, nullable=False)
    statement: Mapped[str] = mapped_column(Text, nullable=False)
    entities: Mapped[list | None] = mapped_column(JSON, nullable=True)
    scope: Mapped[str] = mapped_column(String, nullable=False, server_default="all")
    domain_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    proposal_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    origin: Mapped[str | None] = mapped_column(String, nullable=True)
    reason: Mapped[str | None] = mapped_column(String, nullable=True)
    observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source_session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    source_turn_id: Mapped[str | None] = mapped_column(String, nullable=True)
    source_message_id: Mapped[str | None] = mapped_column(String, nullable=True)
    captured_signal_id: Mapped[str | None] = mapped_column(String, nullable=True)
    client: Mapped[str | None] = mapped_column(String, nullable=True)
    client_session_id: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        UniqueConstraint("item_id", "revision", name="uq_memory_item_revisions_item_revision"),
        Index("idx_memory_item_revisions_session", "source_session_id"),
    )


class MemoryItemDomain(TestRunTagged, Base):
    __tablename__ = "memory_item_domains"

    item_id: Mapped[str] = mapped_column(String, ForeignKey("memory_items.id", ondelete="CASCADE"), nullable=False)
    domain_id: Mapped[str] = mapped_column(String, ForeignKey("memory_domains.id", ondelete="CASCADE"), nullable=False)
    added_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        PrimaryKeyConstraint("item_id", "domain_id", name="pk_memory_item_domains"),
        Index("idx_memory_item_domains_domain", "domain_id"),
    )


class MemoryItemUsage(TestRunTagged, Base):
    __tablename__ = "memory_item_usage"

    source: Mapped[str] = mapped_column(String, nullable=False)
    thread_id: Mapped[str] = mapped_column(String, nullable=False)
    item_id: Mapped[str] = mapped_column(String, ForeignKey("memory_items.id", ondelete="CASCADE"), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        PrimaryKeyConstraint("source", "thread_id", "item_id", "revision", "kind", name="pk_memory_item_usage"),
        CheckConstraint("kind IN ('delivered', 'retrieved')", name="ck_memory_item_usage_kind"),
        Index("idx_memory_item_usage_item_seen", "item_id", "first_seen_at"),
    )


class MemoryItemDismissal(TestRunTagged, Base):
    __tablename__ = "memory_item_dismissals"

    user_id: Mapped[str] = mapped_column(String, nullable=False)
    item_id: Mapped[str] = mapped_column(String, ForeignKey("memory_items.id", ondelete="CASCADE"), nullable=False)
    dismissed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        PrimaryKeyConstraint("user_id", "item_id", name="pk_memory_item_dismissals"),
        Index("idx_memory_item_dismissals_item", "item_id"),
    )


class MemoryItemLink(TestRunTagged, Base):
    __tablename__ = "memory_item_links"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    personal_item_id: Mapped[str] = mapped_column(
        String, ForeignKey("memory_items.id", ondelete="CASCADE", name="fk_memory_item_links_item"), nullable=False
    )
    signal_id: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="submitted")
    target_kind: Mapped[str | None] = mapped_column(String, nullable=True)
    target_action: Mapped[str | None] = mapped_column(String, nullable=True)
    target_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('submitted', 'applied', 'not_applied', 'withdrawn')", name="ck_memory_item_links_status"
        ),
        Index("idx_memory_item_links_item", "personal_item_id"),
        Index("idx_memory_item_links_signal", "signal_id"),
        Index(
            "uq_memory_item_links_one_submitted",
            "personal_item_id",
            unique=True,
            postgresql_where=text("status = 'submitted'"),
        ),
        Index("idx_memory_item_links_submitted", "created_at", "id", postgresql_where=text("status = 'submitted'")),
    )
