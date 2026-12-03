"""SQLAlchemy models behind Artifacts (PG-ONLY, A3 ratchet — no src/db.py step).

Spec: docs/superpowers/specs/2026-09-15-publications-design.md §5.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
these are brand-new app-state tables, so they get an Alembic revision
(``0153_artifacts``) and no matching ``_vN_to_v(N+1)`` step in
``src/db.py``, and their repositories
(``src/repositories/artifacts_pg.py``,
``src/repositories/artifact_comments_pg.py``) have no DuckDB sibling.
Resolving them on a DuckDB-backed instance raises
``src.repositories.RequiresPostgresBackend``, which the app-wide handler
turns into a typed ``501``.

``head_version`` deliberately carries NO composite foreign key to
``artifact_versions``: the head is recomputed inside the same transaction
that publishes or deletes a version (``ArtifactsPgRepository.recompute_head``),
and a real FK there would need to be DEFERRABLE to survive the intermediate
state of those transactions. The invariant is enforced by the service, and
the repository's recompute is the single writer.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    DDL,
    REAL,
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    Sequence,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    event,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, BYTEA, JSONB, TSVECTOR
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.dialects.postgresql.base import ischema_names
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import UserDefinedType

from src import db_home_page_ddl
from src.db_pg import Base

ARTIFACT_VISIBILITIES: tuple[str, ...] = ("instance", "public")
ARTIFACT_AUDIENCES: tuple[str, ...] = ("everyone", "shared")
ARTIFACT_CONTENT_KINDS: tuple[str, ...] = ("document", "sheet")
ARTIFACT_STATUSES: tuple[str, ...] = ("draft", "final", "trashed")
HEAD_MODES: tuple[str, ...] = ("latest", "pinned")
VERSION_STATES: tuple[str, ...] = ("reserved", "live")
#: Stored sharing levels above plain read. Product names (2026-09-23):
#: ``read`` = Reader, ``contribute`` = Commenter, ``manage`` = Editor — see
#: ``app.artifacts.access.ROLE_NAMES``. The stored values never changed.
GRANT_LEVELS: tuple[str, ...] = ("contribute", "manage")
SOURCE_TYPES: tuple[str, ...] = ("html", "markdown")
#: Who wrote a version's summary (wave 3): the publisher or their assistant
#: (trusted as given), or the optional server-side LLM job.
SUMMARY_SOURCES: tuple[str, ...] = ("author", "llm")
#: The security review a version needs before ``viewer``-mode data flows to
#: its script (migration ``0157``, ``src/artifacts/code_review.py``). NULL on
#: the row means "never requested"; anything but ``approved`` holds the data.
CODE_REVIEW_STATES: tuple[str, ...] = ("pending", "approved", "flagged", "needs_admin", "error")

#: Wave 2 (live data). ``none`` is the default and the only mode that
#: needs no backing identity: ``shared`` runs every query once under the
#: artifact's service account and stores the result, ``viewer`` runs them
#: per signed-in reader and stores nothing.
DATA_MODES: tuple[str, ...] = ("none", "shared", "viewer")

#: Where a recorded read came from (wave 2 readership).
READ_SOURCES: tuple[str, ...] = ("page", "raw", "review")

#: Change-notification kinds. ``read`` reaches owner webhooks only; a
#: reader's watch may ask for ``version`` and ``comment``.
WEBHOOK_KINDS: tuple[str, ...] = ("read", "version", "comment")

#: A comment thread's lifecycle (migration ``0156``), passage and document
#: comments alike. An author withdrawing their own open comment lands on
#: ``dismissed`` with a note; nothing is ever deleted by a status change.
COMMENT_STATUSES: tuple[str, ...] = ("open", "addressed", "dismissed")
COMMENT_REACTIONS: tuple[str, ...] = ("up", "down", "heart")


class Artifact(Base):
    __tablename__ = "artifacts"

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
    # -- migration 0156 -- who may comment and who sees the threads. With
    # ``comments_open`` off only Commenters and Editors may comment; with ``comments_visible`` off a non-Editor sees only the
    # threads they started.
    comments_open: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    comments_visible: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    reader_menu: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    form_responses: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    design_system_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    content_system_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    writing_style_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    # -- wave 2: live data, readership (migration 0154_artifacts_live_data) --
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
    #: Moves only when what PRODUCES the live data changes (data mode,
    #: backing account, ``remote_allowed``); stored snapshots are bound to it.
    #: Sharing and link changes move ``share_generation`` instead and leave
    #: the snapshots servable — the audience rule guards who may read them.
    data_generation: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    public_snapshot_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    # -- migration 0167 -- status-bar expiry: non-null only while status is
    # 'final' (enforced by ArtifactService, not here); cleared on every
    # transition away from 'final'.
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # -- migration 0167 (fix round 2) -- per-artifact presentation-mode
    # setting: 'off' (no reader-menu Present item; #present still works),
    # 'available' (today's behaviour, the default), 'start' (the reader head
    # opens straight into presentation mode).
    presentation: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'available'"))
    open_as: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'viewer'"))
    # -- migration 0168 -- expiry-reminder settings. ``expiry_reminder_days``
    # NULL means the instance default applies, 0 turns the reminder off; ``expiry_revision`` is bumped by
    # ArtifactService whenever ``expires_at`` or ``expiry_reminder_days``
    # moves, which is what makes a stale ``artifact_expiry_notices`` row for
    # the OLD revision moot rather than a duplicate to suppress.
    expiry_reminder_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    expiry_remind_editors: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    expiry_reminder_agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    expiry_revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    # -- migration 0170 -- "Ask Agnes" companion chat settings (spec §5.2):
    # ``chat_enabled`` is the per-artifact opt-in (behind the instance switch
    # ``artifacts.chat.enabled``); ``chat_agent_id`` optionally pins an agent
    # the SETTING user owns, FK-less like ``expiry_reminder_agent_id`` and
    # cleared by the agent-delete cascade rather than a constraint.
    chat_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    chat_agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    # -- migration 0173 -- per-item reader-menu deny-list (``src/artifacts/
    # reader_menu.py``): the item keys the author hides. Empty list (the
    # default) is today's full menu. Hiding a shortcut is discoverability,
    # never access control.
    reader_menu_hidden: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    # -- migration 0176 -- an Editor's suggested questions for the companion
    # chat (issue #2983): a JSON list of short strings, NULL when none.
    # Validated by ``ArtifactsService.update_settings``, offered as one-click
    # chips on the Ask page and in a Discuss conversation.
    chat_suggested_questions: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    live_cursors: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    cover_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    cover_sha256: Mapped[str | None] = mapped_column(String, nullable=True)
    cover_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    content_kind: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'document'"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    original_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    original_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    origin: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'person'"))
    imported_from: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    import_state: Mapped[str | None] = mapped_column(String, nullable=True)
    import_digest: Mapped[str | None] = mapped_column(String, nullable=True)
    import_lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    import_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    import_progress: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    brain_state: Mapped[str | None] = mapped_column(String, nullable=True)
    brain_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    brain_changed_by: Mapped[str | None] = mapped_column(String, nullable=True)
    brain_domain_id: Mapped[str | None] = mapped_column(String, nullable=True)
    home_page_id: Mapped[str] = mapped_column(Text, Computed("'ap_' || md5('home:' || id)", persisted=True))
    link_words: Mapped[str | None] = mapped_column(
        String, ForeignKey("artifact_link_words.words", name="fk_artifacts_link_words"), nullable=True
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["id", "home_page_id"],
            ["artifact_pages.artifact_id", "artifact_pages.id"],
            name="fk_artifacts_home_page",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        UniqueConstraint("link_words", name="uq_artifacts_link_words"),
        Index("ix_artifacts_owner", "owner_user_id"),
        Index("ix_artifacts_status", "status"),
        Index("ix_artifacts_effective_created", text("COALESCE(original_created_at, created_at)")),
        Index("ix_artifacts_effective_updated", text("COALESCE(last_edited_at, original_updated_at, updated_at)")),
        CheckConstraint(
            "last_edited_at IS NULL OR original_updated_at IS NOT NULL", name="ck_artifacts_last_edited_original"
        ),
        CheckConstraint("origin ~ '^[a-z][a-z0-9_]{0,31}$'", name="ck_artifacts_origin"),
        Index("ix_artifacts_import_state", "import_state", postgresql_where=text("import_state IS NOT NULL")),
        CheckConstraint("brain_state IN ('added', 'declined')", name="ck_artifacts_brain_state"),
        Index("ix_artifacts_brain_added", "brain_state", postgresql_where=text("brain_state = 'added'")),
        CheckConstraint(
            "import_state IS NULL OR import_state IN ('importing', 'failed')", name="ck_artifacts_import_state"
        ),
        Index(
            "uq_artifacts_owner_import_digest",
            "owner_user_id",
            "import_digest",
            unique=True,
            postgresql_where=text("import_digest IS NOT NULL AND (import_state IS NULL OR import_state = 'importing')"),
        ),
        CheckConstraint("presentation IN ('off', 'available', 'start')", name="ck_artifacts_presentation"),
        CheckConstraint("open_as IN ('viewer', 'full_page')", name="ck_artifacts_open_as"),
        CheckConstraint("content_kind IN ('document', 'sheet')", name="ck_artifacts_content_kind"),
        CheckConstraint(
            "expiry_reminder_days IS NULL OR (expiry_reminder_days >= 0 AND expiry_reminder_days <= 365)",
            name="ck_artifacts_expiry_reminder_days",
        ),
    )


class ArtifactVersion(Base):
    __tablename__ = "artifact_versions"

    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), primary_key=True)
    number: Mapped[int] = mapped_column(Integer, primary_key=True)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'reserved'"))
    author_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    author_agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    base_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_type: Mapped[str] = mapped_column(String, nullable=False)
    html_key: Mapped[str] = mapped_column(Text, nullable=False)
    source_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    html_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    source_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    workbook_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    workbook_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    html_sha256: Mapped[str | None] = mapped_column(String, nullable=True)
    design_system_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    design_system_ref_state: Mapped[str | None] = mapped_column(String, nullable=True)
    content_system_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    content_system_digest: Mapped[str | None] = mapped_column(String, nullable=True)
    writing_style_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    writing_style_digest: Mapped[str | None] = mapped_column(String, nullable=True)
    # -- wave 2 -- the ``queries.json`` that travels with this version's
    # content. Queries are immutable with the version they were published
    # with; ``queries_hash`` is what a data token is bound to, so promoting
    # a version with different queries invalidates the tokens minted for the
    # old one without any extra bookkeeping.
    queries_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    queries_hash: Mapped[str | None] = mapped_column(String, nullable=True)
    queries_metrics: Mapped[list[Any] | None] = mapped_column(JSONB, nullable=True)
    # -- wave 3 (migration ``0152``) -- a summary and keywords per version,
    # used for search and shown for the head version in the list and on the
    # detail page. Bounds and normalization live in
    # ``src/artifacts/summaries.py``; ``summary_source`` is one of
    # ``SUMMARY_SOURCES`` (NULL while there is no summary).
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    keywords: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    summary_source: Mapped[str | None] = mapped_column(String, nullable=True)
    properties: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    # -- migration ``0157`` -- the security review ``viewer``-mode data waits
    # for (``src/artifacts/code_review.py``). ``code_review_run`` fences a
    # result write to the request it answers; an admin override clears it.
    code_review_state: Mapped[str | None] = mapped_column(String, nullable=True)
    code_review_findings: Mapped[list[dict] | None] = mapped_column(JSONB, nullable=True)
    code_review_reviewer: Mapped[str | None] = mapped_column(String, nullable=True)
    code_review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    code_review_binding: Mapped[str | None] = mapped_column(String, nullable=True)
    code_review_policy: Mapped[str | None] = mapped_column(String, nullable=True)
    code_review_run: Mapped[str | None] = mapped_column(String, nullable=True)
    code_review_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    code_review_reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # -- migration ``0158`` -- an Editor's re-run budget for this version: how
    # many re-runs since ``code_review_rerun_window_at`` (admins are not counted).
    code_review_reruns: Mapped[int | None] = mapped_column(Integer, nullable=True)
    code_review_rerun_window_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    actions: Mapped[list[Any] | None] = mapped_column(JSONB, nullable=True)
    actions_hash: Mapped[str | None] = mapped_column(String, nullable=True)
    cover_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    cover_sha256: Mapped[str | None] = mapped_column(String, nullable=True)
    publish_token: Mapped[str | None] = mapped_column(String, nullable=True)
    reserved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    finalized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    imported_author_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    imported_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    imported_original_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    imported_queries_key: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        Index("ix_artifact_versions_state", "artifact_id", "state"),
        Index(
            "uq_artifact_versions_publish_token",
            "artifact_id",
            "publish_token",
            unique=True,
            postgresql_where=text("publish_token IS NOT NULL"),
        ),
        Index(
            "ix_artifact_versions_publish_token", "publish_token", postgresql_where=text("publish_token IS NOT NULL")
        ),
        CheckConstraint(
            "code_review_state IS NULL OR code_review_state IN ('pending', 'approved', 'flagged', 'needs_admin', 'error')",
            name="ck_artifact_versions_code_review_state",
        ),
        CheckConstraint(
            "design_system_ref_state IS NULL OR design_system_ref_state IN ('resolved', 'unresolved')",
            name="ck_artifact_versions_design_system_ref_state",
        ),
        CheckConstraint(
            "(content_system_ref IS NULL) = (content_system_digest IS NULL)",
            name="ck_artifact_versions_content_system_pinned",
        ),
        CheckConstraint(
            "(writing_style_ref IS NULL) = (writing_style_digest IS NULL)",
            name="ck_artifact_versions_writing_style_pinned",
        ),
    )


class ArtifactGrant(Base):
    """``contribute`` (Commenter) / ``manage`` (Editor) above the plain read
    grant (Reader).

    Plain read for an ``instance/shared`` artifact stays an ordinary
    ``resource_grants`` row so ``/admin/access`` and the Share dialog keep
    working; this table only carries the levels above it.
    """

    __tablename__ = "artifact_grants"

    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), primary_key=True)
    group_id: Mapped[str] = mapped_column(String, ForeignKey("user_groups.id", ondelete="CASCADE"), primary_key=True)
    level: Mapped[str] = mapped_column(String, nullable=False)
    assigned_by: Mapped[str | None] = mapped_column(String, nullable=True)
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class ArtifactUserGrant(Base):
    """A direct, per-user sharing grant (migration ``0167``, spec §1 Data).

    Unlike :class:`ArtifactGrant`, which only carries the levels above plain
    read for a GROUP (plain read is an ordinary ``resource_grants`` row so
    ``/admin/access`` keeps working), a direct user grant needs no matching
    ``resource_grants`` row: all three stored levels (``read`` /
    ``contribute`` / ``manage``) live in this one table.

    ``seen_at`` (fix round 1), not ``assigned_at``, drives the "New" badge:
    it is NULL for a brand-new grant, set the first time the grantee opens
    the artifact through a reader route (independent of the
    ``readership_enabled`` switch — see ``app/api/artifacts_reader.py``'s
    ``_record_read``), and left untouched by a level change.
    """

    __tablename__ = "artifact_user_grants"

    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    level: Mapped[str] = mapped_column(String, nullable=False)
    assigned_by: Mapped[str | None] = mapped_column(String, nullable=True)
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_artifact_user_grants_user", "user_id"),
        CheckConstraint("level IN ('read', 'contribute', 'manage')", name="ck_artifact_user_grants_level"),
    )


class ArtifactCommentThread(Base):
    """One comment thread — the only way someone else contributes.

    Two kinds (migration ``0156``): a **passage** comment anchors to a quote
    (``selector`` set, W3C TextQuoteSelector); a **document** comment has no
    anchor (``selector`` NULL), an optional ``title`` and a Markdown body of
    up to 200 KB. ``status`` is the lifecycle an Editor moves it through;
    ``addressed`` always names the version that addressed it.
    """

    __tablename__ = "artifact_comment_threads"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False)
    page_id: Mapped[str] = mapped_column(Text, nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    selector: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    origin: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'comment'"))
    author_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    author_guest_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("artifact_guests.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'open'"))
    addressed_in_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    status_by: Mapped[str | None] = mapped_column(String, nullable=True)
    status_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    imported_author_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    imported_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    imported_original_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    imported_status_by_name: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        ForeignKeyConstraint(
            ["artifact_id", "page_id"],
            ["artifact_pages.artifact_id", "artifact_pages.id"],
            name="fk_artifact_comment_threads_page",
            ondelete="CASCADE",
        ),
        Index("ix_artifact_comment_threads_page_version", "artifact_id", "page_id", "version_number"),
        Index("ix_pub_comment_threads_pub_version", "artifact_id", "version_number"),
        Index("ix_pub_comment_threads_pub_status", "artifact_id", "status", "created_at"),
        CheckConstraint("status IN ('open', 'addressed', 'dismissed')", name="ck_pub_comment_threads_status"),
        CheckConstraint("origin IN ('comment', 'form')", name="ck_pub_comment_threads_origin"),
        CheckConstraint(
            "(status = 'addressed') = (addressed_in_version IS NOT NULL)", name="ck_pub_comment_threads_addressed"
        ),
        CheckConstraint("author_user_id IS NULL OR author_guest_id IS NULL", name="ck_pub_comment_threads_one_author"),
    )


class ArtifactCommentReply(Base):
    __tablename__ = "artifact_comment_replies"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    thread_id: Mapped[str] = mapped_column(
        String, ForeignKey("artifact_comment_threads.id", ondelete="CASCADE"), nullable=False
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    author_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    author_guest_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("artifact_guests.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    imported_author_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    imported_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    imported_original_id: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        Index("ix_pub_comment_replies_thread", "thread_id"),
        CheckConstraint("author_user_id IS NULL OR author_guest_id IS NULL", name="ck_pub_comment_replies_one_author"),
    )


class ArtifactCommentMention(Base):
    __tablename__ = "artifact_comment_mentions"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    thread_id: Mapped[str] = mapped_column(
        String, ForeignKey("artifact_comment_threads.id", ondelete="CASCADE"), nullable=False
    )
    target_id: Mapped[str] = mapped_column(String, nullable=False)
    mentioned_user_id: Mapped[str] = mapped_column(String, nullable=False)
    mentioned_by_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    email_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        UniqueConstraint("target_id", "mentioned_user_id", name="uq_artifact_comment_mentions_target_user"),
        Index("ix_artifact_comment_mentions_thread", "thread_id"),
    )


class ArtifactCommentReaction(Base):
    __tablename__ = "artifact_comment_reactions"

    target_id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, primary_key=True)
    thread_id: Mapped[str] = mapped_column(
        String, ForeignKey("artifact_comment_threads.id", ondelete="CASCADE"), nullable=False
    )
    reply_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("artifact_comment_replies.id", ondelete="CASCADE"), nullable=True
    )
    reaction: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        CheckConstraint("reaction IN ('up', 'down', 'heart')", name="ck_artifact_comment_reactions_reaction"),
        Index("ix_artifact_comment_reactions_thread", "thread_id"),
        Index("ix_artifact_comment_reactions_reply", "reply_id"),
    )


class ArtifactCounter(Base):
    """Quota counters (§16), one row per (scope, key, time bucket).

    The bucket is part of the primary key, which is what makes a window roll
    over by simply writing to a different bucket instead of resetting a row.
    """

    __tablename__ = "artifact_counters"

    scope: Mapped[str] = mapped_column(String, primary_key=True)
    key: Mapped[str] = mapped_column(String, primary_key=True)
    bucket: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))


class ArtifactLinkWords(Base):
    __tablename__ = "artifact_link_words"
    __table_args__ = (Index("ix_artifact_link_words_artifact", "artifact_id"),)

    words: Mapped[str] = mapped_column(String, primary_key=True)
    artifact_id: Mapped[str] = mapped_column(String, nullable=False)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ArtifactBlobDeletion(Base):
    """Durable deletion outbox.

    A row's blobs are enqueued in the SAME transaction that deletes its
    metadata, so a crash between the two can only leave orphaned blobs (which
    the worker's reconcile pass finds), never a live row pointing at a blob
    that is already gone.
    """

    __tablename__ = "artifact_blob_deletions"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    object_key: Mapped[str] = mapped_column(Text, nullable=False)
    artifact_id: Mapped[str | None] = mapped_column(String, nullable=True)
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

    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), primary_key=True)
    query_name: Mapped[str] = mapped_column(String, primary_key=True)
    generation: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    queries_hash: Mapped[str] = mapped_column(String, nullable=False)
    object_key: Mapped[str] = mapped_column(Text, nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    columns: Mapped[list[Any] | None] = mapped_column(JSONB, nullable=True)
    #: The last SUCCESSFUL refresh (migration ``0150``): a failed query keeps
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
    #: The artifact's ``data_generation`` this row was produced under. A
    #: snapshot is served only while it equals the artifact's current value
    #: and ``refreshed_by`` equals its current backing account, so a change
    #: of what produces the data retires it in the same write.
    data_generation: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    source_bases: Mapped[list[Any] | None] = mapped_column(JSONB, nullable=True)
    result_id: Mapped[str | None] = mapped_column(String, nullable=True)
    evidence: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    source_tables: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    result_duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_attempt_duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_attempt_status: Mapped[str | None] = mapped_column(String, nullable=True)


class ArtifactMetricUsage(Base):
    __tablename__ = "artifact_metric_usage"

    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), primary_key=True)
    query_name: Mapped[str] = mapped_column(String, primary_key=True)
    metric_id: Mapped[str] = mapped_column(String, nullable=False)
    approval_id: Mapped[str] = mapped_column(String, nullable=False)

    __table_args__ = (Index("ix_artifact_metric_usage_metric_id", "metric_id"),)


class ArtifactVisit(Base):
    __tablename__ = "artifact_visits"

    id: Mapped[str] = mapped_column(PG_UUID(as_uuid=False), primary_key=True)
    artifact_id: Mapped[str] = mapped_column(Text, ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False)
    page_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    version_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    utm_source: Mapped[str | None] = mapped_column(String(100), nullable=True)
    utm_medium: Mapped[str | None] = mapped_column(String(100), nullable=True)
    utm_campaign: Mapped[str | None] = mapped_column(String(100), nullable=True)
    utm_term: Mapped[str | None] = mapped_column(String(100), nullable=True)
    utm_content: Mapped[str | None] = mapped_column(String(100), nullable=True)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    interacted: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    active_seconds: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    scroll_max_pct: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    scroll_mode: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'none'"))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    admitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    last_report_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    webhook_pending: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    user_id: Mapped[str | None] = mapped_column(Text, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    reader_binding: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    __table_args__ = (
        CheckConstraint("scroll_mode IN ('document', 'element', 'none')", name="ck_artifact_visits_scroll_mode"),
        CheckConstraint("scroll_max_pct BETWEEN 0 AND 100", name="ck_artifact_visits_scroll_pct"),
        Index("ix_artifact_visits_closing", "closed_at", "last_report_at"),
        Index("ix_artifact_visits_artifact", "artifact_id", "started_at"),
        Index("ix_artifact_visits_admitted", "artifact_id", "admitted_at"),
        Index("ix_artifact_visits_webhook_pending", "closed_at", postgresql_where=text("webhook_pending")),
    )


class ArtifactRead(Base):
    """One recorded read, at most one per reader per artifact per 15 minutes.

    The window is enforced by the repository's ``record``: a guarded INSERT
    for the sliding window, backed by a unique index on the fixed window slot
    (``window_bucket``) with ``ON CONFLICT DO NOTHING`` so two concurrent
    serves cannot both count, and "already counted" stays an ordinary False
    return rather than an integrity error the caller must catch.

    A public-link reader with no Agnes identity is stored as ``anonymous``
    with ``user_id`` NULL — a count, never a person.
    """

    __tablename__ = "artifact_reads"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    anonymous: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    source: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'page'"))
    named: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    read_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    #: The fixed window slot of ``read_at`` (migration ``0150``). The unique
    #: index over it is what makes the per-window dedup hold under concurrent
    #: serves; NULL on rows written before it existed.
    window_bucket: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    guest_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("artifact_guests.id", ondelete="CASCADE"), nullable=True
    )

    __table_args__ = (
        Index("ix_artifact_reads_pub_read_at", "artifact_id", text("read_at DESC")),
        Index(
            "ux_artifact_reads_window",
            "artifact_id",
            text("COALESCE(user_id, '')"),
            text("COALESCE(guest_id, '')"),
            "anonymous",
            "window_bucket",
            unique=True,
        ),
        CheckConstraint("user_id IS NULL OR guest_id IS NULL", name="ck_artifact_reads_one_reader"),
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
    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    signing_key: Mapped[str] = mapped_column(Text, nullable=False)
    events: Mapped[list[Any] | None] = mapped_column(JSONB, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    created_by: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    failures: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    auth_header_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    auth_header_value_enc: Mapped[bytes | None] = mapped_column(BYTEA, nullable=True)

    __table_args__ = (
        Index("ix_artifact_webhooks_pub", "artifact_id"),
        CheckConstraint(
            "(auth_header_name IS NULL) = (auth_header_value_enc IS NULL)",
            name="ck_artifact_webhooks_auth_header",
        ),
    )


class ArtifactUserTag(Base):
    """One private label a user put on an artifact (migration ``0151``).

    Private to ``user_id``: no read path ever returns another user's rows.
    Normalization (trimmed, lower-case, 1-40 chars, at most 20 per artifact
    per user) is enforced by ``src/repositories/artifact_user_tags_pg.py``,
    the single writer; the table only guarantees uniqueness.
    """

    __tablename__ = "artifact_user_tags"

    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), primary_key=True)
    tag: Mapped[str] = mapped_column(String, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (Index("ix_artifact_user_tags_user_tag", "user_id", "tag"),)


class ArtifactWatchChannel(Base):
    """Where a user's artifact watches deliver (migration ``0154``).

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
    # The channel "Watch" on the artifacts list reuses (migration 0155) — at
    # most one per user.
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    auth_header_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    auth_header_value_enc: Mapped[bytes | None] = mapped_column(BYTEA, nullable=True)

    __table_args__ = (
        Index("uq_artifact_watch_channels_default", "user_id", unique=True, postgresql_where=text("is_default")),
        CheckConstraint("target_kind IN ('url', 'agent')", name="ck_artifact_watch_channels_kind"),
        CheckConstraint(
            "(target_kind = 'url' AND url IS NOT NULL AND signing_key IS NOT NULL) OR "
            "(target_kind = 'agent' AND agent_id IS NOT NULL AND agent_slug IS NOT NULL "
            "AND instruction IS NOT NULL)",
            name="ck_artifact_watch_channels_target",
        ),
        CheckConstraint(
            "deliver_to IN ('agnes', 'telegram', 'slack', 'google_chat')", name="ck_artifact_watch_channels_deliver_to"
        ),
        CheckConstraint("digest_minutes >= 0 AND digest_minutes <= 1440", name="ck_artifact_watch_channels_digest"),
        CheckConstraint(
            "(auth_header_name IS NULL) = (auth_header_value_enc IS NULL)",
            name="ck_artifact_watch_channels_auth_header",
        ),
        CheckConstraint(
            "auth_header_name IS NULL OR target_kind = 'url'",
            name="ck_artifact_watch_channels_auth_header_url",
        ),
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
    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False)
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
        UniqueConstraint("artifact_id", "channel_id", name="uq_artifact_watches_pub_channel"),
        Index("ix_artifact_watches_pub", "artifact_id"),
        Index("ix_artifact_watches_user", "user_id"),
    )


DECISION_OUTCOMES: tuple[str, ...] = ("accepted", "rejected", "deferred")


class ArtifactDecision(Base):
    """One recorded decision about an artifact (migration ``0180``).

    ``supersedes_id`` names the earlier decision this one replaces; the older
    row is "superseded" by derivation, never by a stored flag.
    """

    __tablename__ = "artifact_decisions"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    statement: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    rationale: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    outcome: Mapped[str] = mapped_column(String, nullable=False)
    decided_by_user_id: Mapped[str | None] = mapped_column(String, ForeignKey("users.id", ondelete="SET NULL"))
    decided_by_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    page_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    version_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_thread_ids: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    supersedes_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("artifact_decisions.id", ondelete="SET NULL"), nullable=True
    )
    recorded_by: Mapped[str | None] = mapped_column(String, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    imported_author_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    imported_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    imported_original_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    imported_recorder_name: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint("outcome IN ('accepted', 'rejected', 'deferred')", name="ck_artifact_decisions_outcome"),
        ForeignKeyConstraint(
            ["artifact_id", "page_id"],
            ["artifact_pages.artifact_id", "artifact_pages.id"],
            name="fk_artifact_decisions_page",
        ),
        Index("ix_artifact_decisions_page", "artifact_id", "page_id"),
        Index("ix_artifact_decisions_artifact", "artifact_id", "decided_at"),
        Index(
            "uq_artifact_decisions_supersedes",
            "supersedes_id",
            unique=True,
            postgresql_where=text("supersedes_id IS NOT NULL"),
        ),
    )


#: Phase of an expiry reminder (migration ``0168``): ``expiring`` fires
#: ``expiry_reminder_days`` before ``expires_at``, ``expired`` fires once the
#: artifact has actually expired.
EXPIRY_NOTICE_PHASES: tuple[str, ...] = ("expiring", "expired")


class ArtifactExpiryNotice(Base):
    """One committed-to-send expiry reminder (migration ``0168``).

    Keyed ``(artifact_id, expiry_revision, phase)`` — the UNIQUE constraint
    is the idempotency gate a worker inserts through
    (``ArtifactsPgRepository.insert_expiry_notice``): a conflict means this
    exact reminder is already claimed, not an error. Cascades with its
    artifact — a deleted artifact's reminder history is moot.
    """

    __tablename__ = "artifact_expiry_notices"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False)
    expiry_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    phase: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "artifact_id", "expiry_revision", "phase", name="uq_artifact_expiry_notices_artifact_rev_phase"
        ),
        CheckConstraint("phase IN ('expiring', 'expired')", name="ck_artifact_expiry_notices_phase"),
    )


class ArtifactUsageEvent(Base):
    """One workspace-usage telemetry event, durably queued (migration ``0168``).

    ``artifact_id`` carries NO foreign key on purpose: an event must outlive
    the artifact it names, so deleting an artifact never cascades into
    erasing what its usage already showed. The delivery worker resolves it
    best-effort against the live ``artifacts`` table when it exists.
    """

    __tablename__ = "artifact_usage_events"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    event_name: Mapped[str] = mapped_column(String, nullable=False)
    artifact_id: Mapped[str | None] = mapped_column(String, nullable=True)
    data_mode: Mapped[str | None] = mapped_column(String, nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    attributes: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        Index("ix_artifact_usage_events_sent_next", "sent_at", "next_attempt_at"),
        Index("ix_artifact_usage_events_artifact_occurred", "artifact_id", "occurred_at"),
    )


class ArtifactUsageTelemetryState(Base):
    """Singleton delivery-health row for workspace usage telemetry
    (migration ``0169``) — one row, ``id = 'default'``.

    Read by ``GET /api/admin/artifacts/usage-telemetry/status`` (Task 4) and
    written by the "Send test" endpoint and the
    ``artifacts-usage-telemetry-flush`` worker (Task 5). See the migration's
    docstring for why this is a dedicated table rather than an existing
    key-value store.
    """

    __tablename__ = "artifact_usage_telemetry_state"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    paused: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    consecutive_exhausted_batches: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    rejected_records: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


ARTIFACT_LINK_KINDS: tuple[str, ...] = ("reference", "related")


class ArtifactSearchIndex(Base):
    __tablename__ = "artifact_search_index"

    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), primary_key=True)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    tsv: Mapped[Any] = mapped_column(TSVECTOR, nullable=False)
    indexed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (Index("ix_artifact_search_index_tsv", "tsv", postgresql_using="gin"),)


class SectionEmbedding(UserDefinedType):
    """A section's embedding: pgvector's ``vector`` where the extension exists, ``real[]`` where it does not."""

    cache_ok = True

    def __init__(self, *_args: Any) -> None:
        super().__init__()

    def get_col_spec(self, **_kw: Any) -> str:
        return "real[]"

    def matches_backend(self, backend_type: Any) -> bool:
        if isinstance(backend_type, SectionEmbedding):
            return True
        return isinstance(backend_type, ARRAY) and isinstance(backend_type.item_type, REAL)


ischema_names.setdefault("vector", SectionEmbedding)


class ArtifactSearchSection(Base):
    __tablename__ = "artifact_search_sections"

    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), primary_key=True)
    page_id: Mapped[str] = mapped_column(String, primary_key=True, server_default=text("''"))
    page_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    ordinal: Mapped[int] = mapped_column(Integer, primary_key=True)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    heading_path: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    section_text: Mapped[str] = mapped_column("text", Text, nullable=False)
    embedding: Mapped[Any] = mapped_column(SectionEmbedding(), nullable=True)
    model_fingerprint: Mapped[str] = mapped_column(Text, primary_key=True)
    index_stamp: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    generation: Mapped[int] = mapped_column(BigInteger, nullable=False)
    template: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    origin: Mapped[str | None] = mapped_column(Text, nullable=True)
    section_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    section_sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    parser_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    indexed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ArtifactLink(Base):
    __tablename__ = "artifact_links"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    source_artifact_id: Mapped[str] = mapped_column(
        String, ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False
    )
    target_artifact_id: Mapped[str] = mapped_column(
        String, ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String, nullable=False)
    source_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        CheckConstraint("kind IN ('reference', 'related')", name="ck_artifact_links_kind"),
        CheckConstraint("source_artifact_id <> target_artifact_id", name="ck_artifact_links_not_self"),
        UniqueConstraint("source_artifact_id", "target_artifact_id", "kind", name="uq_artifact_links_edge"),
        Index("ix_artifact_links_source", "source_artifact_id"),
        Index("ix_artifact_links_target", "target_artifact_id"),
    )


REPORT_ACTION_RUN_STATUSES: tuple[str, ...] = (
    "prepared",
    "running",
    "succeeded",
    "failed",
    "unknown",
    "cancelled",
    "expired",
)


class ReportActionRun(Base):
    __tablename__ = "report_action_runs"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    action_id: Mapped[str] = mapped_column(String, nullable=False)
    actions_hash: Mapped[str] = mapped_column(String, nullable=False)
    agent_id: Mapped[str] = mapped_column(String, nullable=False)
    template_fingerprint: Mapped[str] = mapped_column(String, nullable=False)
    reader_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    scope_mode: Mapped[str] = mapped_column(String, nullable=False)
    scope_key: Mapped[str] = mapped_column(String, nullable=False)
    frozen_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    payload_hash: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'prepared'"))
    session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    external_link: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String, nullable=True)
    prepared_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('prepared', 'running', 'succeeded', 'failed', 'unknown', 'cancelled', 'expired')",
            name="ck_report_action_runs_status",
        ),
        CheckConstraint("scope_mode IN ('viewer', 'shared')", name="ck_report_action_runs_scope_mode"),
        Index("ix_report_action_runs_session", "session_id"),
        Index("ix_report_action_runs_reader", "reader_user_id", "created_at"),
        Index(
            "uq_report_action_runs_prepared",
            "artifact_id",
            "version_number",
            "action_id",
            "reader_user_id",
            unique=True,
            postgresql_where=text("status = 'prepared'"),
        ),
        Index(
            "uq_report_action_runs_reserved",
            "artifact_id",
            "version_number",
            "action_id",
            "scope_key",
            unique=True,
            postgresql_where=text("status IN ('running', 'succeeded', 'unknown')"),
        ),
    )


class ReportActionDispatch(Base):
    __tablename__ = "report_action_dispatches"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    run_id: Mapped[str] = mapped_column(String, ForeignKey("report_action_runs.id", ondelete="CASCADE"), nullable=False)
    session_id: Mapped[str] = mapped_column(String, nullable=False)
    approval_id: Mapped[str] = mapped_column(String, nullable=False)
    runner_generation: Mapped[int] = mapped_column(Integer, nullable=False)
    source_id: Mapped[str] = mapped_column(String, nullable=False)
    tool_id: Mapped[str] = mapped_column(String, nullable=False)
    args_hash: Mapped[str] = mapped_column(String, nullable=False)
    arguments: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    preview: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'pending'"))
    retired_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    runner_decision: Mapped[str | None] = mapped_column(String, nullable=True)
    is_error: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    result_summary: Mapped[str | None] = mapped_column(String, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    authorized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempt_finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "state IN ('pending', 'authorized', 'consumed', 'retired')",
            name="ck_report_action_dispatches_state",
        ),
        UniqueConstraint("session_id", "approval_id", name="uq_report_action_dispatches_approval"),
        Index("ix_report_action_dispatches_run", "run_id"),
        Index(
            "uq_report_action_dispatches_one_write",
            "run_id",
            unique=True,
            postgresql_where=text("state = 'consumed'"),
        ),
    )


ARTIFACT_EVENT_KINDS: tuple[str, ...] = ("version", "status", "comment", "mention", "share")
ARTIFACT_EVENT_AUDIENCES: tuple[str, ...] = ("followers", "recipient")
FOLLOW_SOURCES: tuple[str, ...] = ("manual", "created", "published", "share", "mention", "comment", "reply", "open")
FOLLOW_STATES: tuple[str, ...] = ("active", "suppressed", "skipped_limit")
BACKFILL_STATES: tuple[str, ...] = ("pending", "running", "done")

ARTIFACT_EVENT_POSITION_SEQ = Sequence("artifact_event_position_seq", metadata=Base.metadata)


class ArtifactEvent(Base):
    __tablename__ = "artifact_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    position: Mapped[int | None] = mapped_column(BigInteger, nullable=True, unique=True)
    event_id: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    audience: Mapped[str] = mapped_column(String, nullable=False)
    actor_user_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    actor_agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    target_user_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    thread_id: Mapped[str | None] = mapped_column(String, nullable=True)
    comment_id: Mapped[str | None] = mapped_column(String, nullable=True)
    source_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    positioned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("kind IN ('version', 'status', 'comment', 'mention', 'share')", name="ck_artifact_events_kind"),
        CheckConstraint("audience IN ('followers', 'recipient')", name="ck_artifact_events_audience"),
        Index("ix_artifact_events_artifact_position", "artifact_id", "position"),
        Index("ix_artifact_events_target_position", "target_user_id", "position"),
        Index("ix_artifact_events_unpositioned", "id", postgresql_where=text("position IS NULL")),
        Index("ix_artifact_events_created", "created_at"),
    )


class ArtifactFollow(Base):
    __tablename__ = "artifact_follows"

    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), primary_key=True)
    source: Mapped[str] = mapped_column(String, nullable=False)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'active'"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    last_interaction_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    state_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        CheckConstraint(
            "source IN ('manual', 'created', 'published', 'share', 'mention', 'comment', 'reply', 'open')",
            name="ck_artifact_follows_source",
        ),
        CheckConstraint("state IN ('active', 'suppressed', 'skipped_limit')", name="ck_artifact_follows_state"),
        Index("ix_artifact_follows_user_state", "user_id", "state"),
    )


class PersonalAgentSetting(Base):
    __tablename__ = "personal_agent_settings"

    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    auto_follow: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    backfill_state: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'pending'"))
    backfill_done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    digest_local_time: Mapped[str | None] = mapped_column(String, nullable=True)
    timezone: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        CheckConstraint("backfill_state IN ('pending', 'running', 'done')", name="ck_personal_agent_settings_backfill"),
    )


WORKING_COPY_MODES: tuple[str, ...] = ("document", "slides")


class ArtifactWorkingCopy(Base):
    __tablename__ = "artifact_working_copies"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    owner_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    artifact_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("artifacts.id", ondelete="SET NULL"), nullable=True
    )
    page_id: Mapped[str | None] = mapped_column(
        String,
        ForeignKey("artifact_pages.id", ondelete="CASCADE", name="fk_artifact_working_copies_page"),
        nullable=True,
    )
    parent_working_copy_id: Mapped[str | None] = mapped_column(
        String,
        ForeignKey("artifact_working_copies.id", ondelete="CASCADE", name="fk_artifact_working_copies_parent"),
        nullable=True,
    )
    position: Mapped[int | None] = mapped_column(Integer, nullable=True)
    planned_page_id: Mapped[str | None] = mapped_column(String, nullable=True)
    title: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    markdown: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    mode: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'document'"))
    revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    base_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    published_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    published_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    assistant_chat: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        Index("ix_artifact_working_copies_owner", "owner_user_id", "updated_at"),
        Index(
            "uq_artifact_working_copies_target_owner",
            "artifact_id",
            text("(coalesce(page_id, 'home'))"),
            "owner_user_id",
            unique=True,
            postgresql_where=text("artifact_id IS NOT NULL"),
        ),
        Index("ix_artifact_working_copies_page", "page_id", postgresql_where=text("page_id IS NOT NULL")),
        Index(
            "ix_artifact_working_copies_parent",
            "parent_working_copy_id",
            postgresql_where=text("parent_working_copy_id IS NOT NULL"),
        ),
        Index(
            "uq_artifact_working_copies_planned_page",
            "planned_page_id",
            unique=True,
            postgresql_where=text("planned_page_id IS NOT NULL"),
        ),
        CheckConstraint(
            "parent_working_copy_id IS NULL OR (artifact_id IS NULL AND page_id IS NULL AND position IS NOT NULL "
            "AND planned_page_id IS NOT NULL AND parent_working_copy_id <> id)",
            name="ck_artifact_working_copies_draft_page",
        ),
        CheckConstraint("mode IN ('document', 'slides')", name="ck_artifact_working_copies_mode"),
    )


ASSIST_SPEND_STATES: tuple[str, ...] = ("reserved", "settled", "released", "unknown")


class ArtifactEditorAssistSpend(Base):
    __tablename__ = "artifact_editor_assist_spend"

    attempt_id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    working_copy_id: Mapped[str] = mapped_column(String, nullable=False)
    day: Mapped[date] = mapped_column(Date, nullable=False)
    model: Mapped[str] = mapped_column(String, nullable=False)
    reserved_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False)
    actual_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), nullable=True)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'reserved'"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    action: Mapped[str | None] = mapped_column(String, nullable=True)
    from_comment: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    followup: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    proposal_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    outcome: Mapped[str | None] = mapped_column(String, nullable=True)
    outcome_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "state IN ('reserved', 'settled', 'released', 'unknown')",
            name="ck_artifact_editor_assist_spend_state",
        ),
        CheckConstraint(
            "outcome IS NULL OR outcome IN ('accepted', 'rejected')",
            name="ck_artifact_editor_assist_spend_outcome",
        ),
        Index("ix_artifact_editor_assist_spend_user_day", "user_id", "day"),
    )


class ArtifactPage(Base):
    __tablename__ = "artifact_pages"
    __table_args__ = (
        Index("ix_artifact_pages_parent", "artifact_id"),
        Index("ix_artifact_pages_tree_parent", "artifact_id", "parent_page_id"),
        UniqueConstraint("artifact_id", "id", name="uq_artifact_pages_artifact_id_id"),
        ForeignKeyConstraint(
            ["artifact_id", "parent_page_id"],
            ["artifact_pages.artifact_id", "artifact_pages.id"],
            name="fk_artifact_pages_tree_parent",
            ondelete="SET NULL (parent_page_id)",
        ),
        CheckConstraint(
            "parent_page_id IS NULL OR (parent_page_id <> id AND kind = 'page' "
            "AND parent_page_id <> 'ap_' || md5('home:' || artifact_id))",
            name="ck_artifact_pages_tree_parent",
        ),
        CheckConstraint(
            "last_edited_at IS NULL OR original_updated_at IS NOT NULL", name="ck_artifact_pages_last_edited_original"
        ),
        CheckConstraint("kind IN ('home', 'page')", name="ck_artifact_pages_kind"),
        CheckConstraint(
            "(kind = 'home') = (id = 'ap_' || md5('home:' || artifact_id))", name="ck_artifact_pages_home_id"
        ),
        CheckConstraint(
            "kind = 'page' OR (head_version IS NULL AND latest_version = 0 AND trashed_at IS NULL)",
            name="ck_artifact_pages_home_unpublished",
        ),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True)
    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'page'"))
    title: Mapped[str] = mapped_column(Text, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    parent_page_id: Mapped[str | None] = mapped_column(Text)
    tree_position: Mapped[int | None] = mapped_column(Integer)
    original_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    original_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    head_version: Mapped[int | None] = mapped_column(Integer)
    latest_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    trashed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ArtifactPageAlias(Base):
    __tablename__ = "artifact_page_aliases"
    __table_args__ = (
        ForeignKeyConstraint(
            ["artifact_id", "page_id"],
            ["artifact_pages.artifact_id", "artifact_pages.id"],
            name="fk_artifact_page_aliases_page",
            ondelete="CASCADE",
        ),
        CheckConstraint("alias ~ '^ap_[0-9a-f]{32}$'", name="ck_artifact_page_aliases_alias"),
        Index("ix_artifact_page_aliases_page", "artifact_id", "page_id"),
    )
    artifact_id: Mapped[str] = mapped_column(Text, primary_key=True)
    alias: Mapped[str] = mapped_column(Text, primary_key=True)
    page_id: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ArtifactRevisionLinkScan(Base):
    __tablename__ = "artifact_revision_link_scans"
    __table_args__ = (
        ForeignKeyConstraint(
            ["artifact_id", "page_id"],
            ["artifact_pages.artifact_id", "artifact_pages.id"],
            name="fk_artifact_revision_link_scans_page",
            ondelete="CASCADE",
        ),
        CheckConstraint("truncation IN ('links', 'budget')", name="ck_artifact_revision_link_scans_truncation"),
    )
    artifact_id: Mapped[str] = mapped_column(Text, nullable=False)
    page_id: Mapped[str] = mapped_column(Text, primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    truncation: Mapped[str | None] = mapped_column(Text)
    unreadable: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    done: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    scanned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ArtifactRevisionLink(Base):
    __tablename__ = "artifact_revision_links"
    __table_args__ = (
        ForeignKeyConstraint(
            ["artifact_id", "page_id"],
            ["artifact_pages.artifact_id", "artifact_pages.id"],
            name="fk_artifact_revision_links_page",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["page_id", "revision"],
            ["artifact_revision_link_scans.page_id", "artifact_revision_link_scans.revision"],
            name="fk_artifact_revision_links_scan",
            ondelete="CASCADE",
        ),
        CheckConstraint("target_ref ~ '^(home|ap_[0-9a-f]{32})$'", name="ck_artifact_revision_links_target"),
        Index("ix_artifact_revision_links_target", "artifact_id", "target_ref"),
    )
    artifact_id: Mapped[str] = mapped_column(Text, nullable=False)
    page_id: Mapped[str] = mapped_column(Text, primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    ordinal: Mapped[int] = mapped_column(Integer, primary_key=True)
    target_ref: Mapped[str] = mapped_column(Text, nullable=False)


ARTIFACT_ASSET_GENERATION_SEQ = Sequence("artifact_asset_generation_seq", metadata=Base.metadata)


class ArtifactAsset(Base):
    __tablename__ = "artifact_assets"
    __table_args__ = (
        ForeignKeyConstraint(["artifact_id"], ["artifacts.id"], name="fk_artifact_assets_artifact", ondelete="CASCADE"),
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="ck_artifact_assets_sha256"),
        CheckConstraint("generation >= 1", name="ck_artifact_assets_generation"),
        CheckConstraint("size >= 0", name="ck_artifact_assets_size"),
        CheckConstraint("media_class IN ('image', 'video', 'audio', 'file')", name="ck_artifact_assets_class"),
        CheckConstraint("state IN ('pending', 'ready', 'deleting')", name="ck_artifact_assets_state"),
        UniqueConstraint("object_key", name="uq_artifact_assets_object_key"),
        Index("ix_artifact_assets_state", "state", "unused_since"),
    )
    artifact_id: Mapped[str] = mapped_column(Text, primary_key=True)
    sha256: Mapped[str] = mapped_column(Text, primary_key=True)
    generation: Mapped[int] = mapped_column(BigInteger, nullable=False)
    size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    media_type: Mapped[str] = mapped_column(Text, nullable=False)
    media_class: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"))
    object_key: Mapped[str] = mapped_column(Text, nullable=False)
    filename: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    unused_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    uploaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    upload_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ArtifactAssetRef(Base):
    __tablename__ = "artifact_asset_refs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["artifact_id", "sha256"],
            ["artifact_assets.artifact_id", "artifact_assets.sha256"],
            name="fk_artifact_asset_refs_asset",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "holder_kind IN ('revision', 'working_copy', 'comment_thread', 'comment_reply')",
            name="ck_artifact_asset_refs_holder",
        ),
    )
    artifact_id: Mapped[str] = mapped_column(Text, primary_key=True)
    sha256: Mapped[str] = mapped_column(Text, primary_key=True)
    holder_kind: Mapped[str] = mapped_column(Text, primary_key=True)
    holder_id: Mapped[str] = mapped_column(Text, primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, primary_key=True, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ArtifactAssetLease(Base):
    __tablename__ = "artifact_asset_leases"
    __table_args__ = (
        ForeignKeyConstraint(
            ["artifact_id", "sha256"],
            ["artifact_assets.artifact_id", "artifact_assets.sha256"],
            name="fk_artifact_asset_leases_asset",
            ondelete="CASCADE",
        ),
        Index("ix_artifact_asset_leases_expires", "expires_at"),
    )
    artifact_id: Mapped[str] = mapped_column(Text, primary_key=True)
    sha256: Mapped[str] = mapped_column(Text, primary_key=True)
    holder: Mapped[str] = mapped_column(Text, primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ArtifactRevisionOutline(Base):
    __tablename__ = "artifact_revision_outlines"
    __table_args__ = (
        ForeignKeyConstraint(
            ["artifact_id", "page_id"],
            ["artifact_pages.artifact_id", "artifact_pages.id"],
            name="fk_artifact_revision_outlines_page",
            ondelete="CASCADE",
        ),
        CheckConstraint("status IN ('ok', 'no_source', 'too_many')", name="ck_artifact_revision_outlines_status"),
    )
    artifact_id: Mapped[str] = mapped_column(Text, nullable=False)
    page_id: Mapped[str] = mapped_column(Text, primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    source_sha256: Mapped[str | None] = mapped_column(Text)
    parser_version: Mapped[int] = mapped_column(Integer, nullable=False)
    section_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    sections: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    source_kind: Mapped[str | None] = mapped_column(Text)
    parser_settings: Mapped[Any | None] = mapped_column(JSONB)


class ArtifactMediaConversion(Base):
    __tablename__ = "artifact_media_conversions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["artifact_id", "page_id"],
            ["artifact_pages.artifact_id", "artifact_pages.id"],
            name="fk_artifact_media_conversions_page",
            ondelete="CASCADE",
        ),
    )
    artifact_id: Mapped[str] = mapped_column(Text, nullable=False)
    page_id: Mapped[str] = mapped_column(Text, primary_key=True)
    publish_token: Mapped[str] = mapped_column(Text, primary_key=True)
    revision: Mapped[int | None] = mapped_column(Integer)
    converted: Mapped[int] = mapped_column(Integer, nullable=False)
    uploaded: Mapped[int] = mapped_column(Integer, nullable=False)
    skipped: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    inline_bytes_removed: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ArtifactTextEdit(Base):
    __tablename__ = "artifact_text_edits"
    __table_args__ = (
        CheckConstraint("companion IN ('none', 'patched')", name="ck_artifact_text_edits_companion"),
        Index(
            "uq_artifact_text_edits_key",
            "artifact_id",
            "key_sha256",
            unique=True,
            postgresql_where=text("key_sha256 IS NOT NULL"),
        ),
        ForeignKeyConstraint(
            ["artifact_id"], ["artifacts.id"], name="fk_artifact_text_edits_artifact", ondelete="CASCADE"
        ),
    )
    artifact_id: Mapped[str] = mapped_column(String, primary_key=True)
    publish_token: Mapped[str] = mapped_column(Text, primary_key=True)
    request_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    replacements: Mapped[int] = mapped_column(Integer, nullable=False)
    companion: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    key_sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ArtifactHtmlWorkingCopy(Base):
    __tablename__ = "artifact_html_working_copies"
    __table_args__ = (
        CheckConstraint("kind IN ('html', 'composed')", name="ck_artifact_html_working_copies_kind"),
        UniqueConstraint("artifact_id", "owner_user_id", name="uq_artifact_html_working_copies_owner"),
        ForeignKeyConstraint(
            ["artifact_id"], ["artifacts.id"], name="fk_artifact_html_working_copies_artifact", ondelete="CASCADE"
        ),
        ForeignKeyConstraint(
            ["owner_user_id"], ["users.id"], name="fk_artifact_html_working_copies_owner", ondelete="CASCADE"
        ),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True)
    artifact_id: Mapped[str] = mapped_column(String, nullable=False)
    owner_user_id: Mapped[str] = mapped_column(String, nullable=False)
    base_version: Mapped[int] = mapped_column(Integer, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ArtifactWorkingCopyRevision(Base):
    __tablename__ = "artifact_working_copy_revisions"
    __table_args__ = (
        Index(
            "uq_artifact_working_copy_revisions_key",
            "working_copy_id",
            "key_sha256",
            unique=True,
            postgresql_where=text("key_sha256 IS NOT NULL"),
        ),
        ForeignKeyConstraint(
            ["working_copy_id"],
            ["artifact_html_working_copies.id"],
            name="fk_artifact_working_copy_revisions_copy",
            ondelete="CASCADE",
        ),
    )
    working_copy_id: Mapped[str] = mapped_column(String, primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    html: Mapped[str] = mapped_column(Text, nullable=False)
    companion: Mapped[str | None] = mapped_column(Text, nullable=True)
    parts: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    html_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    ops: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    receipt: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    restored_from: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chat_session_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    turn_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    key_sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    request_sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ArtifactWorkingCopyMdEdit(Base):
    __tablename__ = "artifact_working_copy_md_edits"
    __table_args__ = (
        Index(
            "uq_artifact_working_copy_md_edits_key",
            "working_copy_id",
            "key_sha256",
            unique=True,
            postgresql_where=text("key_sha256 IS NOT NULL"),
        ),
        ForeignKeyConstraint(
            ["working_copy_id"],
            ["artifact_working_copies.id"],
            name="fk_artifact_working_copy_md_edits_copy",
            ondelete="CASCADE",
        ),
    )
    working_copy_id: Mapped[str] = mapped_column(String, primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    before_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    markdown_before: Mapped[str] = mapped_column(Text, nullable=False)
    markdown: Mapped[str] = mapped_column(Text, nullable=False)
    ops: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    receipt: Mapped[Any] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    restored_from: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chat_session_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    turn_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    key_sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    request_sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ArtifactPart(Base):
    __tablename__ = "artifact_parts"
    __table_args__ = (
        CheckConstraint(
            "role IN ('manifest', 'design', 'behaviour', 'content', 'data')", name="ck_artifact_parts_role"
        ),
        ForeignKeyConstraint(["artifact_id"], ["artifacts.id"], name="fk_artifact_parts_artifact", ondelete="CASCADE"),
        Index("ix_artifact_parts_claimed_at", "claimed_at"),
    )
    artifact_id: Mapped[str] = mapped_column(String, primary_key=True)
    sha256: Mapped[str] = mapped_column(Text, primary_key=True)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    claim_token: Mapped[str] = mapped_column(Text, nullable=False)
    claimed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ArtifactVersionPart(Base):
    __tablename__ = "artifact_version_parts"
    __table_args__ = (
        CheckConstraint(
            "role IN ('manifest', 'design', 'behaviour', 'content', 'data')", name="ck_artifact_version_parts_role"
        ),
        ForeignKeyConstraint(
            ["artifact_id", "number"],
            ["artifact_versions.artifact_id", "artifact_versions.number"],
            name="fk_artifact_version_parts_version",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["artifact_id", "sha256"],
            ["artifact_parts.artifact_id", "artifact_parts.sha256"],
            name="fk_artifact_version_parts_part",
        ),
        Index("ix_artifact_version_parts_part", "artifact_id", "sha256"),
    )
    artifact_id: Mapped[str] = mapped_column(String, primary_key=True)
    number: Mapped[int] = mapped_column(Integer, primary_key=True)
    role: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, primary_key=True, server_default=text("''"))
    sha256: Mapped[str] = mapped_column(Text, nullable=False)


class ArtifactLookLock(Base):
    __tablename__ = "artifact_look_locks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["artifact_id"], ["artifacts.id"], name="fk_artifact_look_locks_artifact", ondelete="CASCADE"
        ),
    )
    artifact_id: Mapped[str] = mapped_column(String, primary_key=True)
    design_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    behaviour_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    locked_by_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    locked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ArtifactPageVersion(Base):
    __tablename__ = "artifact_page_versions"
    __table_args__ = (
        CheckConstraint("state IN ('reserved', 'live')", name="ck_artifact_page_versions_state"),
        UniqueConstraint("page_id", "publish_token", name="uq_artifact_page_versions_token"),
    )
    page_id: Mapped[str] = mapped_column(String, ForeignKey("artifact_pages.id", ondelete="CASCADE"), primary_key=True)
    number: Mapped[int] = mapped_column(Integer, primary_key=True)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'reserved'"))
    source_type: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'markdown'"))
    title: Mapped[str] = mapped_column(Text, nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    base_version: Mapped[int | None] = mapped_column(Integer)
    author_user_id: Mapped[str | None] = mapped_column(String)
    author_agent_id: Mapped[str | None] = mapped_column(String)
    html_key: Mapped[str] = mapped_column(Text, nullable=False)
    source_key: Mapped[str] = mapped_column(Text, nullable=False)
    html_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    source_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    html_sha256: Mapped[str | None] = mapped_column(String)
    publish_token: Mapped[str | None] = mapped_column(String)
    reserved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    finalized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    imported_author_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    imported_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    imported_original_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    keywords: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    summary_source: Mapped[str | None] = mapped_column(Text, nullable=True)
    properties: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))


class ArtifactSpace(Base):
    __tablename__ = "artifact_spaces"
    __table_args__ = (
        CheckConstraint("home_mode IN ('authored', 'index')", name="ck_artifact_spaces_home_mode"),
        CheckConstraint("index_layout IN ('cards', 'compact', 'list')", name="ck_artifact_spaces_index_layout"),
        CheckConstraint("revision >= 0", name="ck_artifact_spaces_revision"),
    )
    home_mode: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'authored'"))
    index_layout: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'cards'"))
    navigation_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    map_initially_open: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), primary_key=True)
    created_by: Mapped[str | None] = mapped_column(String, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ArtifactSpaceMember(Base):
    __tablename__ = "artifact_space_members"
    __table_args__ = (
        CheckConstraint("space_artifact_id <> member_artifact_id", name="ck_artifact_space_members_self"),
        CheckConstraint("position >= 0", name="ck_artifact_space_members_position"),
        Index("ix_artifact_space_members_member", "member_artifact_id"),
    )
    space_artifact_id: Mapped[str] = mapped_column(
        String, ForeignKey("artifact_spaces.artifact_id", ondelete="CASCADE"), primary_key=True
    )
    member_artifact_id: Mapped[str] = mapped_column(
        String, ForeignKey("artifacts.id", ondelete="CASCADE"), primary_key=True
    )
    group_label: Mapped[str | None] = mapped_column(String(200), nullable=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    created_by: Mapped[str | None] = mapped_column(String, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ArtifactAgentContentGrant(Base):
    __tablename__ = "artifact_agent_content_grants"
    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), primary_key=True)
    agent_id: Mapped[str] = mapped_column(String, ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True)
    granted_by: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ArtifactAccessEnd(Base):
    __tablename__ = "artifact_access_ends"
    __table_args__ = (
        CheckConstraint(
            "target_kind IN ('public_link', 'everyone', 'group', 'user')", name="ck_artifact_access_ends_kind"
        ),
        CheckConstraint(
            "(target_kind IN ('public_link', 'everyone')) = (target_id = '')", name="ck_artifact_access_ends_target"
        ),
        CheckConstraint(
            "ends_at > '-infinity'::timestamptz AND ends_at < 'infinity'::timestamptz",
            name="ck_artifact_access_ends_finite",
        ),
        Index("ix_artifact_access_ends_ends_at", "ends_at"),
    )
    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), primary_key=True)
    target_kind: Mapped[str] = mapped_column(String, primary_key=True)
    target_id: Mapped[str] = mapped_column(Text, primary_key=True)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    schedule_id: Mapped[str] = mapped_column(PG_UUID(as_uuid=False), nullable=False)
    set_by: Mapped[str | None] = mapped_column(String, nullable=True)
    set_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    ended_recorded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class ArtifactDataApproval(Base):
    __tablename__ = "artifact_data_approvals"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'approved', 'declined', 'revoked', 'lapsed', 'withdrawn')",
            name="ck_artifact_data_approvals_status",
        ),
        CheckConstraint("jsonb_typeof(tables) = 'array'", name="ck_artifact_data_approvals_tables"),
        Index(
            "uq_artifact_data_approvals_open",
            "artifact_id",
            "user_id",
            unique=True,
            postgresql_where=text("status IN ('pending', 'approved')"),
        ),
        Index("ix_artifact_data_approvals_user", "user_id"),
        Index("ix_artifact_data_approvals_identity", "identity_user_id"),
    )
    id: Mapped[str] = mapped_column(String, primary_key=True)
    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    identity_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    tables: Mapped[list] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False)
    lapse_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    requested_by: Mapped[str | None] = mapped_column(String, nullable=True)
    requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_by: Mapped[str | None] = mapped_column(String, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class ArtifactRecentOpen(Base):
    __tablename__ = "artifact_recent_opens"
    __table_args__ = (
        CheckConstraint("char_length(title_seen) <= 300", name="ck_artifact_recent_opens_title_len"),
        Index("ix_artifact_recent_opens_user_time", "user_id", "last_opened_at", "artifact_id"),
        Index("ix_artifact_recent_opens_time", "last_opened_at"),
        Index("ix_artifact_recent_opens_artifact", "artifact_id"),
    )
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), primary_key=True)
    last_opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    title_seen: Mapped[str] = mapped_column(Text, nullable=False)
    opened_share_id: Mapped[str | None] = mapped_column(Text, nullable=True)


for _table, _statements in (
    (Artifact.__table__, db_home_page_ddl.ARTIFACTS_STATEMENTS),
    (ArtifactPage.__table__, db_home_page_ddl.PAGES_STATEMENTS),
    (ArtifactPageVersion.__table__, db_home_page_ddl.PAGE_VERSIONS_STATEMENTS),
):
    for _statement in _statements:
        event.listen(_table, "after_create", DDL(_statement).execute_if(dialect="postgresql"))
