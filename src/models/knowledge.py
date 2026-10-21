"""SQLAlchemy models for memory domains and the authoring suggestion queues:
memory_domains, memory_domain_suggestions, authoring_suggestions.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class MemoryDomain(Base):
    """v49 first-class domain entity (replaces the v15 scalar
    ``knowledge_items.domain`` string).

    Cover-image / status / soft-delete columns mirror the
    ``data_packages`` shape (same admin upload contract, same
    ``'prod'`` lifecycle default, same ``deleted_at IS NULL`` filter
    convention). ``created_by`` is NULLABLE in DuckDB DDL — mirror it
    so alembic autogenerate doesn't see drift.
    """

    __tablename__ = "memory_domains"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    slug: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    icon: Mapped[str | None] = mapped_column(String, nullable=True)
    color: Mapped[str | None] = mapped_column(String, nullable=True)
    # v50: admin-uploaded cover image (same contract as
    # data_packages.cover_image_url).
    cover_image_url: Mapped[str | None] = mapped_column(String, nullable=True)
    # v51: lifecycle pill ('prod' / 'poc' / 'coming-soon' / 'draft'). No
    # ``category`` column on Memory Domains — the domain IS the
    # classification.
    status: Mapped[str] = mapped_column(String, server_default=text("'prod'"), nullable=False)
    # v54: soft-delete column. DELETE handlers set this; list/get filter
    # ``deleted_at IS NULL``.
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("CURRENT_TIMESTAMP"),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("CURRENT_TIMESTAMP"),
        nullable=False,
    )


class MemoryDomainSuggestion(Base):
    """v55 admin queue: non-admin users propose a domain from the
    /corporate-memory empty state.

    Approve = create a real ``memory_domains`` row + set
    ``status='approved'`` + record ``created_domain_id`` for the
    deep-link. Reject = ``status='rejected'`` with optional
    ``resolution_note``. Resolved rows stay around for audit /
    requester visibility. No FK on ``created_by`` — a deleted user
    must not cascade-nuke their suggestion history.
    """

    __tablename__ = "memory_domain_suggestions"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 'pending' / 'approved' / 'rejected'. DuckDB DDL has no NOT NULL
    # but a server default — mirror the data_packages.status convention
    # and treat as nullable=False on the PG side.
    status: Mapped[str] = mapped_column(String, server_default=text("'pending'"), nullable=False)
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("CURRENT_TIMESTAMP"),
        nullable=False,
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String, nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # On approve, the ``memory_domains.id`` of the freshly created row
    # — lets the admin queue deep-link to the result. No FK because
    # rejected suggestions never populate this column.
    created_domain_id: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (Index("idx_memory_domain_suggestions_status", "status"),)


class AuthoringSuggestion(Base):
    """v77 generic non-admin suggestion queue for the authoring studio
    (data-package / mcp / marketplace / corporate-memory). Mirrors
    ``src/db.py`` ``authoring_suggestions``."""

    __tablename__ = "authoring_suggestions"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    domain: Mapped[str] = mapped_column(String, nullable=False)
    payload: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    status: Mapped[str] = mapped_column(String, server_default=text("'pending'"), nullable=False)
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("CURRENT_TIMESTAMP"),
        nullable=False,
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String, nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_resource_id: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (Index("idx_authoring_suggestions_status", "status"),)
