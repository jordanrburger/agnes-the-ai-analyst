"""SQLAlchemy models behind issue reporting (step 1).

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
no ``src/db.py`` ladder step and no DuckDB repository sibling. See
``docs/migrations.md`` -> "Adding a PG-only feature (post-A3)" and the design
``docs/superpowers/specs/2026-09-09-issue-reporting-step1-design.md``.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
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
    Sequence,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


def issue_ref(report: Mapping[str, Any], *, prefix: str = "#") -> str:
    return report.get("external_key") or f"{prefix}{report['number']}"


ISSUE_KINDS: tuple[str, ...] = ("bug", "wrong_answer", "request", "question", "other")
#: ``awaiting_customer`` is written by ONE caller, the inbound tracker push
#: (``apply_external_change``): support moved the ticket to a state that says
#: the ball is the reporter's. Nothing in Agnes sets it, and a reporter cannot
#: reach it by commenting. It is deliberately vendor-neutral rather than the
#: tracker's own workflow name, or every rename over there becomes a migration
#: here.
ISSUE_STATUSES: tuple[str, ...] = ("open", "awaiting_customer", "resolved")
IGNORED_CHANGE_REASONS: tuple[str, ...] = ("other_ticket", "resolved_unlinked", "released")
#: A LIST FILTER, never a stored value: no row ever holds it. The list filter
#: is exact equality (``issue_reports_pg._list``), so filtering on ``open``
#: alone would drop a report the tracker moved to ``awaiting_customer`` out of
#: the Open tab, hiding the one state that asks the reporter to act. Every
#: default that used to be ``open`` sends this instead.
ISSUE_STATUS_ACTIVE: str = "active"
ISSUE_SURFACES: tuple[str, ...] = ("web", "cli", "mcp")
#: Three parties, not two. ``reporter`` filed the report. ``admin`` is an
#: administrator of THIS instance who is not the reporter, which on a
#: customer-run instance is the customer's own staff rather than whoever runs
#: the support tracker. ``support`` is the tracker side, and only the inbound
#: push writes it.
#:
#: Splitting the last two on 2026-09-22 is the point of the set: one word for
#: both badged a tracker agent's reply **Admin** to a reporter who has no
#: account on anything that person administers. Each side names the party by
#: the role it can verify and no other: this instance knows "administers this
#: instance", the tracker knows "is not a portal customer on this ticket", and
#: neither can tell who employs the other's people.
#:
#: **This is the authority.** Nothing constrains the column itself -- there is
#: no CHECK -- so the two sets below are derived from this one and
#: ``tests/test_issue_comment_author_kinds.py`` holds them to it. A value that
#: is not here is a value nothing can store.
COMMENT_AUTHOR_KINDS: tuple[str, ...] = ("reporter", "admin", "support", "participant")

#: What the inbound push may say, and what each one is stored as.
#:
#: **The sender's ``admin`` is stored as ``support``.** Its ``admin`` is a
#: tracker-side agent; ours is an administrator of this instance, and one word
#: could not hold both. The kind still comes from the sender: only its name is
#: mapped into the vocabulary above, which is a translation and not the local
#: re-derivation ``app/api/support.py`` refuses to do.
#:
#: ``support`` maps to itself so the wire word means ONE thing in both
#: directions. No sender emits it today -- the tracker-side app sends ``admin``
#: for an agent, which is what keeps this change to two deploys and no
#: per-instance gate -- and accepting it is what gives that translation an
#: exit: the day a sender says ``support``, this side already understands it
#: and the alias can go.
WIRE_AUTHOR_KINDS: dict[str, str] = {
    "reporter": "reporter",
    "admin": "support",
    "support": "support",
    "participant": "participant",
}

#: The kinds the outbound queue may send: everything written HERE. ``support``
#: is excluded because it ARRIVED from the tracker, and sending it back would
#: put the tracker's own words on its own ticket twice.
OUTBOUND_AUTHOR_KINDS: tuple[str, ...] = ("reporter", "admin", "participant")

#: The same set as one SQL fragment, so the queue query, the overtake guard
#: and the partial index predicate cannot drift apart. Composed from the tuple
#: above and nothing else: every value is a literal defined in this file, and
#: no caller input reaches it.
#:
#: Written out rather than bound as a parameter because a partial index serves
#: a query only when the planner can prove the query's predicate implies the
#: index's, and it cannot prove that about a value it will not see until
#: execution. An f-string of literals is indistinguishable from a hand-typed
#: one by the time Postgres reads it, which is the point: one source, four
#: identical texts (this file's index, two queries, and migration 0135's own
#: frozen copy).
OUTBOUND_AUTHOR_KINDS_SQL: str = "author_kind IN ({})".format(", ".join(f"'{kind}'" for kind in OUTBOUND_AUTHOR_KINDS))

#: What an external tracker's attachment id may look like.
#:
#: **One definition, because three layers enforce it and a drift between any
#: two of them is silent.** The receiver refuses a ref outside this shape, the
#: fetch refuses to build a path from one, and the serve route refuses to read
#: one back -- and the sender mints a URL segment from it, which the browser
#: renderer matches against the same character class. If the tracker ever
#: emits an id containing, say, a dot, whichever layer widened first would
#: store or serve files another layer answers 404 for, with no error anywhere.
#:
#: Wider than Jira's numeric ids on purpose (the receiver is vendor-neutral),
#: and still narrow enough that nothing here can traverse a path.
ATTACHMENT_ID_RE = re.compile(r"\A[A-Za-z0-9_-]{1,128}\Z")

#: The narrower grammar of the ids the support tracker's intake speaks in
#: both directions: ``comment.attachment_ids`` on an outbound comment and
#: ``removed_attachments`` on an inbound push. 1 to 128 ASCII digits.
#:
#: ``[0-9]``, not ``\d``: Python's ``\d`` also matches every other script's
#: digits, and the intake's JavaScript ``\d`` matches ASCII only, so an id in
#: Arabic-Indic digits would pass here and be refused there.
TRACKER_ATTACHMENT_ID_RE = re.compile(r"\A[0-9]{1,128}\Z")

WIRE_UPLOAD_MAX_BYTES = 3_500_000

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
    external_replies_closed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    external_key_history: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )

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
    #: Every tracker attachment id support removed from this ticket, as the
    #: pushes named them: a union, never replaced. Read when an upload records
    #: its tracker id, so a removal that arrived first still applies.
    #: Migration ``0143``.
    removed_attachment_ids: Mapped[list[str] | None] = mapped_column(ARRAY(Text), nullable=True)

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
    #: How many files the client said it is about to upload (migration 0137).
    #:
    #: The exact counterpart of ``IssueReport.screenshot_expected``, for the
    #: same gap: the uploads ride requests the client cannot start until it
    #: holds this comment's 201, so a send in between reaches the tracker
    #: naming pictures that are not there — and ``external_comment_id`` takes
    #: the row out of the send queue for good. Only the client knows, so only
    #: the client can say; ``0`` is what every non-web caller sends and means
    #: "send it now".
    attachments_expected: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    #: The delivery claim (migration 0139): while in the future, one delivery
    #: of this comment is running and every other defers. A lease, so a
    #: delivery that dies without releasing it stops blocking once it lapses.
    delivery_claimed_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("idx_issue_comments_issue_created", "issue_id", "created_at"),
        Index("idx_issue_comments_owner", "issue_owner_id"),
        Index(
            "uq_issue_comments_external_id",
            "issue_id",
            "external_comment_id",
            unique=True,
            postgresql_where=text("external_comment_id IS NOT NULL"),
        ),
        # The outbound send queue's comment half (migration 0125, widened
        # by 0135). Note this is NOT served by the dedup index below: that
        # one is partial on `external_comment_id IS NOT NULL`, i.e. exactly
        # the rows this query excludes.
        #
        # The kind half is `OUTBOUND_AUTHOR_KINDS_SQL`, the same fragment
        # both queries use, so the predicate and the queries cannot drift
        # apart. It is what keeps a `support` comment out of the queue for
        # free, which is the property the single-kind predicate used to
        # provide for `admin`.
        Index(
            "idx_issue_comments_send_pending",
            "issue_id",
            "created_at",
            "id",
            "next_attempt_at",
            postgresql_where=text(
                f"{OUTBOUND_AUTHOR_KINDS_SQL} AND external_comment_id IS NULL AND external_error IS NULL"
            ),
        ),
    )


class IssueCommentAttachment(Base):
    """A file that arrived with a comment synced from the external tracker.

    A support agent replying with a screenshot reached the reporter as the
    literal ``[image]`` until this existed, while the reporter's own
    screenshot travelled outbound intact — an asymmetry that was easy to miss
    precisely because one direction worked.

    **Refs arrive on the push; bytes are fetched afterwards.** The sender
    names each file and the fetch is a second call it already has credentials
    for, so a thread carrying three screenshots costs the same push as one
    carrying none. Fetched ONCE and stored, like ``screenshot_path``, rather
    than proxied per view.

    The lifecycle lives in three columns and mirrors the outbound send queue
    on ``IssueReport``, deliberately — see migration ``0134`` for why each
    one is shaped the way it is.
    """

    __tablename__ = "issue_comment_attachments"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    comment_id: Mapped[str] = mapped_column(String, ForeignKey("issue_comments.id", ondelete="CASCADE"), nullable=False)
    #: Denormalized from the comment so the serve route authorizes against
    #: the report it has already read instead of joining back through the
    #: thread for every image on the page.
    issue_id: Mapped[str] = mapped_column(String, ForeignKey("issue_reports.id", ondelete="CASCADE"), nullable=False)
    #: The tracker's own id for the file, and the only handle the fetch has.
    external_attachment_id: Mapped[str] = mapped_column(Text, nullable=False)
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    media_type: Mapped[str] = mapped_column(Text, nullable=False)
    #: As the tracker reported it. Read by the fetch, which refuses a file
    #: larger than this instance will hold in memory before requesting it.
    #: Stored rather than derived so that answer does not need the bytes.
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    #: NULL until the bytes land. **The absence IS the fetch queue**, the same
    #: way a NULL ``external_key`` is the send queue: a transient failure
    #: needs no flag, because the next tick simply tries again.
    stored_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    fetch_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    fetch_faults: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    #: Set when support removed the file in the tracker (a push's
    #: ``removed_attachments``). The bytes are unlinked and the row kept, so
    #: the thread can say a file was there. A removed row leaves the fetch
    #: queue and the serve route answers 404 for it. Migration ``0140``.
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        # Per COMMENT, not per issue: one file can legitimately be referenced
        # by two comments (an agent quoting their own earlier screenshot).
        # What it backstops is a duplicate inside ONE payload -- a re-push
        # cannot reach it, because a comment already held is skipped before
        # the attachment loop. See migration 0134.
        Index("uq_issue_comment_attachments_ref", "comment_id", "external_attachment_id", unique=True),
        Index(
            "idx_issue_comment_attachments_pending",
            "next_attempt_at",
            "created_at",
            postgresql_where=text("stored_path IS NULL AND fetch_error IS NULL"),
        ),
        Index("idx_issue_comment_attachments_lookup", "issue_id", "external_attachment_id"),
    )


class IssueCommentUpload(Base):
    """A file the REPORTER (or an admin) attached to a comment they wrote.

    The mirror image of :class:`IssueCommentAttachment`, and deliberately a
    separate table: the two lifecycles are inverted. Inbound, the tracker
    names a file first and the bytes are fetched afterwards, so
    ``external_attachment_id`` is known from the start and ``stored_path IS
    NULL`` is the fetch queue. Here the bytes originate on this instance and
    land BEFORE the row exists, so ``stored_path`` is NOT NULL and the
    absence of ``external_attachment_id`` is the **send** queue. Folding both
    into one table would give its indexes two meanings each.

    The bytes are kept for the life of the report, which is the one place
    this does not mirror inbound: Agnes is the only place they ever were, so
    deleting after delivery would leave a broken image on the reporter's own
    thread.
    """

    __tablename__ = "issue_comment_uploads"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    comment_id: Mapped[str] = mapped_column(String, ForeignKey("issue_comments.id", ondelete="CASCADE"), nullable=False)
    #: Denormalized from the comment so the serve route authorizes against the
    #: report it has already read, exactly as ``IssueCommentAttachment`` does.
    issue_id: Mapped[str] = mapped_column(String, ForeignKey("issue_reports.id", ondelete="CASCADE"), nullable=False)
    #: All three are the browser's word about a file a person picked, so all
    #: three are untrusted. ``filename`` is a column and never part of a path;
    #: it leaves only through ``_content_disposition``.
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    #: Decides two allowlist questions and nothing else: served inline or as a
    #: download, and (in step 3) a media node or a link on the ticket.
    media_type: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    #: NOT NULL, unlike inbound's: the row is written after the bytes land.
    stored_path: Mapped[str] = mapped_column(Text, nullable=False)
    #: The tracker's own (numeric) id for the file, NULL until it holds it.
    #: **The absence IS the send queue**, exactly as a NULL
    #: ``external_comment_id`` is for comments.
    external_attachment_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Non-retryable only, the rule the outbound columns on ``IssueReport``
    #: already state: set on a blip and this file is stranded for ever.
    #:
    #: One meaning whatever wrote it: **this file is not in the tracker's
    #: thread**, with the reason. The tracker refused it; its comment went
    #: without it after the hold gave up; or the tracker holds it but left it
    #: out of the comment (``dropped_attachment_ids``) — the one case where
    #: ``external_attachment_id`` is set as well.
    external_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    #: Set when the file was removed; the bytes are unlinked and the row
    #: kept. Two writers, told apart by ``external_attachment_id`` rather
    #: than a second column: support removing it in the tracker (a push's
    #: ``removed_attachments``, which can only name a file the tracker holds,
    #: so the id is set) and the uploader deleting a file that never left
    #: this instance (allowed only while the id is NULL). Migration ``0140``.
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: The lease a send holds while this file's bytes are on the wire; the
    #: uploader's delete is refused under it. Migration ``0141``.
    send_claimed_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: Stamped right before a send's request goes out and never cleared by it:
    #: the durable record that the file may be on the tracker, which the
    #: uploader's delete refuses on. Migration ``0142``.
    send_attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    link_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        # The send queue (migration 0139, beside its reader
        # `list_pending_uploads`). Partial, so it holds only the files still
        # on their way: a row leaves for good once the tracker has it or it
        # is stamped.
        Index(
            "idx_issue_comment_uploads_pending",
            "next_attempt_at",
            "created_at",
            postgresql_where=text(
                f"external_attachment_id IS NULL AND external_error IS NULL AND size_bytes <= {WIRE_UPLOAD_MAX_BYTES}"
            ),
        ),
        Index("idx_issue_comment_uploads_lookup", "issue_id", "id"),
        Index("idx_issue_comment_uploads_comment", "comment_id"),
        # No uniqueness beyond the primary key: two files with one name on one
        # comment is a thing a person legitimately does, and the id is minted
        # here rather than supplied by anyone.
    )


class IssueParticipant(Base):
    __tablename__ = "issue_participants"

    issue_id: Mapped[str] = mapped_column(String, ForeignKey("issue_reports.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[str] = mapped_column(String, primary_key=True)
    added_by: Mapped[str | None] = mapped_column(String, nullable=True)
    added_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    source: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'agnes'"))
    external_participant_id: Mapped[str | None] = mapped_column(String, nullable=True)
    tracker_key: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        CheckConstraint("source IN ('agnes', 'support_tracker')", name="ck_issue_participants_source"),
        Index("idx_issue_participants_user", "user_id", "issue_id"),
    )


class IssueParticipantEvent(Base):
    __tablename__ = "issue_participant_events"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    issue_id: Mapped[str] = mapped_column(String, ForeignKey("issue_reports.id", ondelete="CASCADE"), nullable=False)
    event: Mapped[str] = mapped_column(String, nullable=False)
    user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    email: Mapped[str | None] = mapped_column(String, nullable=True)
    actor_id: Mapped[str | None] = mapped_column(String, nullable=True)
    source: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'agnes'"))
    reason: Mapped[str | None] = mapped_column(String, nullable=True)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        CheckConstraint(
            "event IN ('added', 'removed', 'left', 'skipped', 'not_on_ticket')",
            name="ck_issue_participant_events_event",
        ),
        CheckConstraint("source IN ('agnes', 'support_tracker')", name="ck_issue_participant_events_source"),
        Index("idx_issue_participant_events_issue", "issue_id", "at"),
    )


class IssueParticipantSend(Base):
    __tablename__ = "issue_participant_sends"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    issue_id: Mapped[str] = mapped_column(String, ForeignKey("issue_reports.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[str] = mapped_column(String, nullable=False)
    action: Mapped[str] = mapped_column(String, nullable=False)
    email: Mapped[str] = mapped_column(String, nullable=False)
    display_name: Mapped[str | None] = mapped_column(String, nullable=True)
    external_participant_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    outcome: Mapped[str | None] = mapped_column(String, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    claimed_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("action IN ('add', 'remove')", name="ck_issue_participant_sends_action"),
        Index(
            "idx_issue_participant_sends_pending",
            "issue_id",
            "user_id",
            "created_at",
            postgresql_where=text("answered_at IS NULL AND error IS NULL"),
        ),
    )
