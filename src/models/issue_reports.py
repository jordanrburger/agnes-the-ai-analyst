"""SQLAlchemy models behind issue reporting (step 1).

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
no ``src/db.py`` ladder step and no DuckDB repository sibling. See
``docs/migrations.md`` -> "Adding a PG-only feature (post-A3)" and the design
``docs/superpowers/specs/2026-09-09-issue-reporting-step1-design.md``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, Sequence, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

ISSUE_KINDS: tuple[str, ...] = ("bug", "wrong_answer", "request", "question", "other")
#: ``awaiting_customer`` is written by ONE caller, the inbound tracker push
#: (``apply_external_change``): support moved the ticket to a state that says
#: the ball is the reporter's. Nothing in Agnes sets it, and a reporter cannot
#: reach it by commenting. It is deliberately vendor-neutral rather than the
#: tracker's own workflow name, or every rename over there becomes a migration
#: here.
ISSUE_STATUSES: tuple[str, ...] = ("open", "awaiting_customer", "resolved")
#: A LIST FILTER, never a stored value: no row ever holds it. The list filter
#: is exact equality (``issue_reports_pg._list``), so filtering on ``open``
#: alone would drop a report the tracker moved to ``awaiting_customer`` out of
#: the Open tab, hiding the one state that asks the reporter to act. Every
#: default that used to be ``open`` sends this instead.
ISSUE_STATUS_ACTIVE: str = "active"
ISSUE_SURFACES: tuple[str, ...] = ("web", "cli", "mcp")
COMMENT_AUTHOR_KINDS: tuple[str, ...] = ("reporter", "admin")

ISSUE_NUMBER_SEQ = Sequence("issue_reports_number_seq")


class IssueReport(Base):
    """One report — a bug, a wrong answer, a missing thing, or "I don't get it".

    ``created_by`` is the user id (not the email): the internal-table row
    filter (``connectors/internal/access.py``) keys ``filter_kind='user_id'``
    on ``user["id"]``. ``number`` is the human id (``#42``); every client
    accepts it interchangeably with ``id``.
    """

    __tablename__ = "issue_reports"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    number: Mapped[int] = mapped_column(
        Integer, ISSUE_NUMBER_SEQ, nullable=False, unique=True, server_default=ISSUE_NUMBER_SEQ.next_value()
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    kind: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'bug'"))
    status: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'open'"))
    created_by: Mapped[str] = mapped_column(String, nullable=False)
    created_by_email: Mapped[str | None] = mapped_column(String, nullable=True)
    source_surface: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'web'"))
    page_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    context_json: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    screenshot_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    last_activity_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String, nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    webhook_delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # -- external tracker mirror (migration 0124) ----------------------
    #
    # Vendor-neutral by requirement (``CONTRIBUTING.md`` -> "Vendor-agnostic
    # public repo"): a configured external endpoint, never a named product.
    # An instance with no tracker configured leaves every one of these NULL
    # for ever.
    #
    # Nullable with no default ON PURPOSE. The ABSENCE of a delivery marker
    # is the retry queue: a failed send leaves ``external_key`` NULL and the
    # next tick re-sends, which is safe because the receiving side keys
    # idempotency on the Agnes id. ``external_error`` is for genuinely
    # non-retryable failures only and must stay clearable, or one transient
    # blip strands a report for ever.
    external_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    external_filed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    external_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The tracker's classification after triage. NULL means nobody has
    #: looked at it yet, and renders as nothing rather than as a default.
    external_category: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The ordering fence for inbound changes, and SEPARATE from
    #: ``updated_at`` because the two measure different clocks:
    #: ``updated_at`` is bumped by every local write, so reusing it would
    #: make the first local comment newer than every later snapshot and
    #: every inbound change would be ignored from then on.
    external_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # -- outbound send scheduling (migration 0126) ---------------------
    #
    # NOT NULL with a default, unlike every column above, and for a reason:
    # these three are read by the send queue's WHERE and ORDER BY on every
    # tick, and a nullable scheduling column means `COALESCE` in the
    # ordering, which no plain index can satisfy.
    #
    #: When this report may next be attempted. Defaults to now, so a new
    #: report is eligible immediately and ordering by this column reduces to
    #: oldest-first until something actually fails.
    #:
    #: **This is what stops a wedged prefix starving the queue.** The window
    #: is `ORDER BY next_attempt_at LIMIT n`, so without it 50 reports that
    #: fail retryably for ever occupy every future batch and report 51 is
    #: never attempted — outbound support stops entirely, silently, for
    #: exactly the newest reports. A transient failure pushes the row into
    #: the future and it yields its slot.
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    #: How many send attempts have failed transiently. Drives the backoff
    #: above, and is the only record of a report that keeps failing without
    #: ever earning an `external_error`.
    external_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    #: Whether the reporter's client said a screenshot is coming.
    #:
    #: The attachment rides the file operation and there is no "attach it
    #: later", while the upload is a SEPARATE request the client cannot start
    #: until it holds the 201 — so a send that happens in between files a
    #: ticket whose screenshot can never be added. The write path already
    #: waits, but that wait is in-process: without this column the queue
    #: cannot tell a report awaiting an upload from any other, and a worker
    #: tick landing in the gap files it bare. Bounded by
    #: `support_sender._SCREENSHOT_GIVE_UP_SECONDS` so a capture that never
    #: arrives costs a delay, never the report.
    screenshot_expected: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))

    __table_args__ = (
        Index("idx_issue_reports_status", "status"),
        Index("idx_issue_reports_created_by", "created_by"),
        # The outbound send queue (migration 0125). Partial because a row
        # leaves the pending set permanently once it is filed or stamped,
        # so the indexed subset stays small while the table grows; the
        # ORDER BY columns ride along in order so the retry tick's sort
        # comes from the index rather than a sequential scan + sort.
        Index(
            "idx_issue_reports_send_pending",
            "next_attempt_at",
            "number",
            postgresql_where=text("external_key IS NULL AND external_error IS NULL"),
        ),
        # How `IssueReportsPgRepository.get` looks a tracker key up (migration
        # 0131). Functional because the lookup folds case AND padding — `teag-123`
        # has to find `TEAG-123`, and a key the tracker stored with stray
        # whitespace has to be reachable by the trimmed string every surface
        # shows. Must match `get`'s expression exactly or it serves nothing. Partial for the same reason as the queue index
        # above, from the other side: NULL is the normal state, so on an
        # instance with no tracker the indexed subset is empty. NOT unique —
        # the namespace is the tracker's, so a duplicate must keep syncing;
        # `get` declines to resolve the ambiguous READ instead of rejecting
        # the write.
        Index(
            "idx_issue_reports_external_key_upper",
            text("UPPER(BTRIM(external_key))"),
            postgresql_where=text("external_key IS NOT NULL"),
        ),
    )


class IssueComment(Base):
    """A public note on an issue by its reporter or an admin.

    ``issue_owner_id`` is denormalized from ``issue_reports.created_by`` so
    the internal table ``agnes_issue_comments`` can filter rows per user
    without a join — a reporter must see an admin's reply on THEIR issue.
    """

    __tablename__ = "issue_comments"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    issue_id: Mapped[str] = mapped_column(String, ForeignKey("issue_reports.id", ondelete="CASCADE"), nullable=False)
    issue_owner_id: Mapped[str] = mapped_column(String, nullable=False)
    author_id: Mapped[str | None] = mapped_column(String, nullable=True)
    author_email: Mapped[str | None] = mapped_column(String, nullable=True)
    author_kind: Mapped[str] = mapped_column(String, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    # -- external tracker mirror (migration 0124) ----------------------
    #: Both the echo guard and the deduplication key. A comment Agnes sent
    #: carries the id the tracker gave it, so the next inbound snapshot
    #: skips it; a comment that arrived carries the id it came with, so a
    #: re-push of the same thread inserts nothing. Authorship cannot do this
    #: job: both reply channels produce reporter-authored comments.
    external_comment_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Outbound send scheduling (migration 0127) — the mirror of the report
    #: columns, for the same starvation. It governs which THREADS the queue
    #: offers, never the order within one: ordering inside a thread is a
    #: correctness property (nothing reorders a tracker thread afterwards),
    #: so `oldest_pending_comment_id` ignores this column by design.
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    external_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    external_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Who wrote it, as the tracker names them. ``author_kind`` only decides
    #: which side of the conversation a comment renders on; this is the
    #: attribution. A synced comment has no ``author_email`` and no
    #: ``author_id``, so without this the page shows no author at all.
    author_display_name: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        Index("idx_issue_comments_issue_created", "issue_id", "created_at"),
        Index("idx_issue_comments_owner", "issue_owner_id"),
        # Partial + unique: the deduplication read and the insert that
        # follows it are two steps, and two inbound pushes for one report
        # can run concurrently. The index is what stops that window
        # producing a duplicate — the loser aborts, the endpoint catches it
        # and answers 409, and the sender re-pushes into a state the read
        # can see. Partial because a locally authored comment has no
        # external id and several such NULLs on one issue are the ordinary
        # case.
        #
        # Tested in two halves, because the race itself cannot be staged
        # deterministically: the constraint's own behaviour against a live
        # database in `tests/db_pg/test_issue_reports_external_pg.py`, and
        # the endpoint's response to it in
        # `TestConcurrentInsertConflict`. Neither test runs two overlapping
        # transactions, and no test here should claim to.
        Index(
            "uq_issue_comments_external_id",
            "issue_id",
            "external_comment_id",
            unique=True,
            postgresql_where=text("external_comment_id IS NOT NULL"),
        ),
        # The outbound send queue's comment half (migration 0125). Note this
        # is NOT served by the dedup index below: that one is partial on
        # `external_comment_id IS NOT NULL`, i.e. exactly the rows this
        # query excludes.
        Index(
            "idx_issue_comments_send_pending",
            "issue_id",
            "created_at",
            "id",
            "next_attempt_at",
            postgresql_where=text(
                "author_kind = 'reporter' AND external_comment_id IS NULL AND external_error IS NULL"
            ),
        ),
    )
