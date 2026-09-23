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

from sqlalchemy import (
    BigInteger,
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

PUBLICATION_VISIBILITIES: tuple[str, ...] = ("instance", "public")
PUBLICATION_AUDIENCES: tuple[str, ...] = ("everyone", "shared")
PUBLICATION_STATUSES: tuple[str, ...] = ("draft", "final", "trashed")
HEAD_MODES: tuple[str, ...] = ("latest", "pinned")
ACCEPT_VERSIONS_MODES: tuple[str, ...] = ("off", "anyone", "shared")
COMMENTS_MODES: tuple[str, ...] = ("anyone", "shared", "off")
VERSION_STATES: tuple[str, ...] = ("reserved", "live", "proposed")
GRANT_LEVELS: tuple[str, ...] = ("contribute", "manage")
SOURCE_TYPES: tuple[str, ...] = ("html", "markdown")
#: Who wrote a version's summary (wave 3): the publisher or their assistant
#: (trusted as given), or the optional server-side LLM job.
SUMMARY_SOURCES: tuple[str, ...] = ("author", "llm")

#: Wave 2 (live data). ``none`` is the default and the only mode that
#: needs no backing identity: ``shared`` runs every query once under the
#: artifact's service account and stores the result, ``viewer`` runs them
#: per signed-in reader and stores nothing.
DATA_MODES: tuple[str, ...] = ("none", "shared", "viewer")

#: Where a recorded read came from (wave 2 readership).
READ_SOURCES: tuple[str, ...] = ("page", "raw", "review")

#: The one webhook event wave 2 ships; the payload names the changed
#: kinds and the receiver reads details back through the API.
WEBHOOK_KINDS: tuple[str, ...] = ("read", "version", "comment", "proposal", "feedback")

#: Wave 3 feedback lifecycle. A submitter withdrawing their own open
#: feedback lands on ``dismissed`` with a note; nothing is ever deleted.
FEEDBACK_STATUSES: tuple[str, ...] = ("open", "addressed", "dismissed")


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
    # -- wave 2: live data, readership (migration 0123_artifacts_live_data) --
    # ``data_mode`` is the switch the whole live-data feature hangs off; it
    # defaults to 'none' so every pre-existing artifact stays exactly as
    # published. ``data_identity_user_id`` is the service account 'shared'
    # mode runs under and is deliberately NOT a foreign key to ``users``:
    # deactivating the backing account must leave the artifact readable with
    # its last snapshot rather than cascade-delete or block the delete.
    data_mode: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'none'"))
    data_identity_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    refresh_min_interval_s: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("3600"))
    remote_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    readership_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    # Monotonic counter bumped by every act that should invalidate the data
    # tokens already in browsers — link rotation, trashing, a sharing change.
    # A token carries the generation it was minted under and a data route
    # refuses a stale one, which is what makes revocation immediate instead
    # of "within 15 minutes".
    share_generation: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    public_snapshot_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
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
    # -- wave 2 -- the ``queries.json`` that travels with this version's
    # content. Queries are immutable with the version they were published
    # with; ``queries_hash`` is what a data token is bound to, so promoting
    # a version with different queries invalidates the tokens minted for the
    # old one without any extra bookkeeping.
    queries_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    queries_hash: Mapped[str | None] = mapped_column(String, nullable=True)
    # -- wave 3 (migration ``0126``) -- a summary and keywords per version,
    # used for search and shown for the head version in the list and on the
    # detail page. Bounds and normalization live in
    # ``src/artifacts/summaries.py``; ``summary_source`` is one of
    # ``SUMMARY_SOURCES`` (NULL while there is no summary).
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    keywords: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    summary_source: Mapped[str | None] = mapped_column(String, nullable=True)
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
    # -- wave 2 -- may this guest submit a proposed version? Defaults to
    # true: a guest who may read and comment already participates, and a
    # proposal is inert until a manager promotes it.
    may_propose: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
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


class ArtifactDataSnapshot(Base):
    """One stored result per (artifact, query name) — wave 2 ``shared`` mode.

    Keyed by the query NAME: there is exactly one current snapshot per query
    and the table is its index, not its history. The objects themselves are
    immutable and run-qualified (``artifacts/{id}/data/g{gen}.{run}/{name}.json``)
    so a superseded run can never overwrite a published one; the row is what
    makes one current, and the reconcile pass sweeps the rest. ``generation`` is the fencing token a refresh
    writes under, so a slow worker whose run was superseded can detect that
    and drop its result instead of overwriting a newer one.

    ``last_error`` lives beside the snapshot on purpose: a failed refresh
    keeps the previous rows readable and records why the refresh failed, so
    the reader chrome can say "data as of X, last refresh failed" instead of
    either lying or going blank.
    """

    __tablename__ = "artifact_data_snapshots"

    publication_id: Mapped[str] = mapped_column(
        String, ForeignKey("publications.id", ondelete="CASCADE"), primary_key=True
    )
    query_name: Mapped[str] = mapped_column(String, primary_key=True)
    generation: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    queries_hash: Mapped[str] = mapped_column(String, nullable=False)
    object_key: Mapped[str] = mapped_column(Text, nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    columns: Mapped[list[Any] | None] = mapped_column(JSONB, nullable=True)
    #: The last SUCCESSFUL refresh (migration ``0124``): a failed query keeps
    #: the previous value, so reader freshness and the refresh cadence both
    #: describe the data actually served. NULL when no run ever succeeded.
    refreshed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, server_default=text("CURRENT_TIMESTAMP")
    )
    refreshed_by: Mapped[str | None] = mapped_column(String, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    #: When a refresh last tried this query, successful or not.
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ArtifactRead(Base):
    """One recorded read, at most one per reader per artifact per 15 minutes.

    The window is enforced by the repository's ``record``: a guarded INSERT
    for the sliding window, backed by a unique index on the fixed window slot
    (``window_bucket``) with ``ON CONFLICT DO NOTHING`` so two concurrent
    serves cannot both count, and "already counted" stays an ordinary False
    return rather than an integrity error the caller must catch.

    A public-link reader with no Agnes identity is stored as ``anonymous``
    with both id columns NULL — a count, never a person.
    """

    __tablename__ = "artifact_reads"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    publication_id: Mapped[str] = mapped_column(
        String, ForeignKey("publications.id", ondelete="CASCADE"), nullable=False
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    guest_id: Mapped[str | None] = mapped_column(String, nullable=True)
    anonymous: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    source: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'page'"))
    read_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    #: The fixed window slot of ``read_at`` (migration ``0124``). The unique
    #: index over it is what makes the per-window dedup hold under concurrent
    #: serves; NULL on rows written before it existed.
    window_bucket: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_artifact_reads_pub_read_at", "publication_id", text("read_at DESC")),
        Index(
            "ux_artifact_reads_window",
            "publication_id",
            text("COALESCE(user_id, '')"),
            text("COALESCE(guest_id, '')"),
            "anonymous",
            "window_bucket",
            unique=True,
        ),
    )


class ArtifactWebhook(Base):
    """A per-artifact change webhook (max 5, enforced by the service).

    ``signing_key`` is the HMAC-SHA256 key deliveries are signed with — shown
    to the owner once at creation (as ``secret``) and never returned again.
    It is stored because signing needs it, like ``agent_webhooks.secret``.
    ``failures`` is a plain counter the delivery worker bumps; deactivating a
    persistently failing endpoint is a decision for the owner, so nothing
    here flips ``active`` on its own.
    """

    __tablename__ = "artifact_webhooks"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    publication_id: Mapped[str] = mapped_column(
        String, ForeignKey("publications.id", ondelete="CASCADE"), nullable=False
    )
    url: Mapped[str] = mapped_column(Text, nullable=False)
    signing_key: Mapped[str] = mapped_column(Text, nullable=False)
    events: Mapped[list[Any] | None] = mapped_column(JSONB, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    created_by: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    failures: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))

    __table_args__ = (Index("ix_artifact_webhooks_pub", "publication_id"),)


class ArtifactUserTag(Base):
    """One private label a user put on an artifact (migration ``0125``).

    Private to ``user_id``: no read path ever returns another user's rows.
    Normalization (trimmed, lower-case, 1-40 chars, at most 20 per artifact
    per user) is enforced by ``src/repositories/artifact_user_tags_pg.py``,
    the single writer; the table only guarantees uniqueness.
    """

    __tablename__ = "artifact_user_tags"

    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    publication_id: Mapped[str] = mapped_column(
        String, ForeignKey("publications.id", ondelete="CASCADE"), primary_key=True
    )
    tag: Mapped[str] = mapped_column(String, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (Index("ix_artifact_user_tags_user_tag", "user_id", "tag"),)


class ArtifactFeedback(Base):
    """One document-level Markdown feedback on one version (migration ``0127``).

    Not a version and not an anchored comment: a reader's (or a guest's)
    consolidated notes, which the owner incorporates into a later version and
    marks ``addressed`` in it. ``author_label`` freezes the author's display
    name at submit time. Validation (body <= 200 KB, title <= 200 chars, who
    may submit/see/resolve) lives in ``src/artifacts/service.py``; the table
    guarantees only the status vocabulary, that someone wrote it, and that
    ``addressed`` always names the version that addressed it.
    """

    __tablename__ = "artifact_feedback"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    publication_id: Mapped[str] = mapped_column(
        String, ForeignKey("publications.id", ondelete="CASCADE"), nullable=False
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    author_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    author_guest_id: Mapped[str | None] = mapped_column(String, nullable=True)
    author_label: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    body_markdown: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'open'"))
    addressed_in_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        CheckConstraint("status IN ('open', 'addressed', 'dismissed')", name="ck_artifact_feedback_status"),
        CheckConstraint(
            "author_user_id IS NOT NULL OR author_guest_id IS NOT NULL", name="ck_artifact_feedback_author"
        ),
        CheckConstraint(
            "(status = 'addressed') = (addressed_in_version IS NOT NULL)", name="ck_artifact_feedback_addressed"
        ),
        Index("ix_artifact_feedback_pub_status_created", "publication_id", "status", "created_at"),
    )


class ArtifactWatchChannel(Base):
    """Where a user's artifact watches deliver (migration ``0128``).

    Owned by one user and reused across every artifact they watch, so many
    watched artifacts share one agent run or one URL POST per digest window.
    ``target_kind='url'`` POSTs a digest signed with ``signing_key`` (shown
    once, like :class:`ArtifactWebhook`'s); ``target_kind='agent'`` runs the
    user's agent with ``instruction`` under the user's own identity and
    relays the answer to ``deliver_to``. ``pending_changes`` is the open
    digest window. The 20-per-user cap, the vocabularies and the surface
    availability checks live in ``src/artifacts/watches.py``.
    """

    __tablename__ = "artifact_watch_channels"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    target_kind: Mapped[str] = mapped_column(String, nullable=False)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    signing_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    agent_slug: Mapped[str | None] = mapped_column(String, nullable=True)
    instruction: Mapped[str | None] = mapped_column(Text, nullable=True)
    deliver_to: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'agnes'"))
    digest_minutes: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("15"))
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    failure_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    last_delivery_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status: Mapped[str | None] = mapped_column(String, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    pending_changes: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    # The channel "Watch" on the artifacts list reuses (migration 0129) — at
    # most one per user.
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))

    __table_args__ = (
        Index("uq_artifact_watch_channels_default", "user_id", unique=True, postgresql_where=text("is_default")),
        CheckConstraint("target_kind IN ('url', 'agent')", name="ck_artifact_watch_channels_kind"),
        CheckConstraint(
            "(target_kind = 'url' AND url IS NOT NULL AND signing_key IS NOT NULL) OR "
            "(target_kind = 'agent' AND agent_id IS NOT NULL AND agent_slug IS NOT NULL "
            "AND instruction IS NOT NULL)",
            name="ck_artifact_watch_channels_target",
        ),
        CheckConstraint("deliver_to IN ('agnes', 'telegram', 'slack')", name="ck_artifact_watch_channels_deliver_to"),
        CheckConstraint("digest_minutes >= 0 AND digest_minutes <= 1440", name="ck_artifact_watch_channels_digest"),
        UniqueConstraint("user_id", "name", name="uq_artifact_watch_channels_name"),
        Index("ix_artifact_watch_channels_user", "user_id"),
    )


class ArtifactWatch(Base):
    """One user's subscription to one artifact through one channel (``0128``).

    Created by anyone who may READ the artifact, visible only to that user
    (and an admin, for support) — never to the artifact's owner.
    ``last_status``/``last_error`` record a change deliberately not
    delivered for this artifact (access revoked, artifact trashed).
    """

    __tablename__ = "artifact_watches"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    publication_id: Mapped[str] = mapped_column(
        String, ForeignKey("publications.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    channel_id: Mapped[str] = mapped_column(
        String, ForeignKey("artifact_watch_channels.id", ondelete="CASCADE"), nullable=False
    )
    events: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    last_status: Mapped[str | None] = mapped_column(String, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        UniqueConstraint("publication_id", "channel_id", name="uq_artifact_watches_pub_channel"),
        Index("ix_artifact_watches_pub", "publication_id"),
        Index("ix_artifact_watches_user", "user_id"),
    )
