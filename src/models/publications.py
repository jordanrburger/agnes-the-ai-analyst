"""SQLAlchemy models behind Artifacts (PG-ONLY, A3 ratchet — no src/db.py step).

Product naming note (2026-09-22): the feature these tables back was renamed
"Publications" -> "Artifacts" everywhere a user or agent sees it — routes,
CLI, MCP tools, web pages. Table names, column names, this module's path,
the migration id (``0122_publications``) and every class name below are
schema and stay frozen under the old name; only the product-facing surface
changed. See ``changelog.d/artifacts.md`` and ``docs/artifacts.md``.

Spec: docs/superpowers/specs/2026-09-15-publications-design.md §5.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
these are brand-new app-state tables, so they get an Alembic revision
(``0122_publications``) and no matching ``_vN_to_v(N+1)`` step in
``src/db.py``, and their repositories
(``src/repositories/publications_pg.py``,
``src/repositories/publication_comments_pg.py``) have no DuckDB sibling.
Resolving them on a DuckDB-backed instance raises
``src.repositories.RequiresPostgresBackend``, which the app-wide handler
turns into a typed ``501``.

``head_version`` deliberately carries NO composite foreign key to
``publication_versions``: the head is recomputed inside the same transaction
that promotes or deletes a version (``PublicationsPgRepository.recompute_head``),
and a real FK there would need to be DEFERRABLE to survive the intermediate
state of those transactions. The invariant is enforced by the service, and
the repository's recompute is the single writer.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

PUBLICATION_VISIBILITIES: tuple[str, ...] = ("instance", "public")
PUBLICATION_AUDIENCES: tuple[str, ...] = ("everyone", "shared")
PUBLICATION_STATUSES: tuple[str, ...] = ("draft", "final", "trashed")
HEAD_MODES: tuple[str, ...] = ("latest", "pinned")
ACCEPT_VERSIONS_MODES: tuple[str, ...] = ("off", "anyone", "shared")
COMMENTS_MODES: tuple[str, ...] = ("anyone", "shared", "off")
VERSION_STATES: tuple[str, ...] = ("reserved", "live", "proposed")
GRANT_LEVELS: tuple[str, ...] = ("contribute", "manage")
SOURCE_TYPES: tuple[str, ...] = ("html", "markdown")


class Publication(Base):
    __tablename__ = "publications"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    share_id: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    owner_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id"), nullable=False)
    created_by_agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_by_context: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    visibility: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'instance'"))
    instance_audience: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'shared'"))
    password_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    password_epoch: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    status: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'draft'"))
    trashed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    head_mode: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'latest'"))
    head_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    next_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    accept_versions_mode: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'off'"))
    comments_mode: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'anyone'"))
    reader_menu: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    design_system_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        Index("ix_publications_owner", "owner_user_id"),
        Index("ix_publications_status", "status"),
    )


class PublicationVersion(Base):
    __tablename__ = "publication_versions"

    publication_id: Mapped[str] = mapped_column(
        String, ForeignKey("publications.id", ondelete="CASCADE"), primary_key=True
    )
    number: Mapped[int] = mapped_column(Integer, primary_key=True)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'reserved'"))
    author_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    author_guest_id: Mapped[str | None] = mapped_column(String, nullable=True)
    author_agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    base_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_type: Mapped[str] = mapped_column(String, nullable=False)
    html_key: Mapped[str] = mapped_column(Text, nullable=False)
    source_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    html_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    source_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    html_sha256: Mapped[str | None] = mapped_column(String, nullable=True)
    design_system_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    reserved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    finalized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (Index("ix_publication_versions_state", "publication_id", "state"),)


class PublicationGrant(Base):
    """``contribute`` / ``manage`` above the plain read grant.

    Plain read for an ``instance/shared`` publication stays an ordinary
    ``resource_grants`` row so ``/admin/access`` and the Share dialog keep
    working; this table only carries the levels above it.
    """

    __tablename__ = "publication_grants"

    publication_id: Mapped[str] = mapped_column(
        String, ForeignKey("publications.id", ondelete="CASCADE"), primary_key=True
    )
    group_id: Mapped[str] = mapped_column(String, ForeignKey("user_groups.id", ondelete="CASCADE"), primary_key=True)
    level: Mapped[str] = mapped_column(String, nullable=False)
    assigned_by: Mapped[str | None] = mapped_column(String, nullable=True)
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class PublicationCommentThread(Base):
    __tablename__ = "publication_comment_threads"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    publication_id: Mapped[str] = mapped_column(
        String, ForeignKey("publications.id", ondelete="CASCADE"), nullable=False
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    selector: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    author_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    author_guest_id: Mapped[str | None] = mapped_column(String, nullable=True)
    resolved: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    resolved_by: Mapped[str | None] = mapped_column(String, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (Index("ix_pub_comment_threads_pub_version", "publication_id", "version_number"),)


class PublicationCommentReply(Base):
    __tablename__ = "publication_comment_replies"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    thread_id: Mapped[str] = mapped_column(
        String, ForeignKey("publication_comment_threads.id", ondelete="CASCADE"), nullable=False
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    author_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    author_guest_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (Index("ix_pub_comment_replies_thread", "thread_id"),)


class PublicationInvitation(Base):
    __tablename__ = "publication_invitations"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    publication_id: Mapped[str] = mapped_column(
        String, ForeignKey("publications.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    secret_hash: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[str] = mapped_column(String, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (Index("ix_pub_invitations_pub", "publication_id"),)


class PublicationCounter(Base):
    """Quota counters (§16), one row per (scope, key, time bucket).

    The bucket is part of the primary key, which is what makes a window roll
    over by simply writing to a different bucket instead of resetting a row.
    """

    __tablename__ = "publication_counters"

    scope: Mapped[str] = mapped_column(String, primary_key=True)
    key: Mapped[str] = mapped_column(String, primary_key=True)
    bucket: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))


class PublicationBlobDeletion(Base):
    """Durable deletion outbox.

    A row's blobs are enqueued in the SAME transaction that deletes its
    metadata, so a crash between the two can only leave orphaned blobs (which
    the worker's reconcile pass finds), never a live row pointing at a blob
    that is already gone.
    """

    __tablename__ = "publication_blob_deletions"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    object_key: Mapped[str] = mapped_column(Text, nullable=False)
    publication_id: Mapped[str | None] = mapped_column(String, nullable=True)
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (Index("ix_pub_blob_deletions_pending", "done_at"),)
