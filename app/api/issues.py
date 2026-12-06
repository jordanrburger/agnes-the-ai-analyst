"""Issue reports — REST surface ("Report a problem", step 1).

**Postgres-only** (A3 PG-first ratchet). Every route resolves
``issue_reports_repo()`` through a dependency, so on a DuckDB-backed instance
``RequiresPostgresBackend`` is raised *before* the request body is even
validated and ``app/main.py`` translates it to a typed
``501 requires_postgres_backend`` — never a hand-rolled try/except, and never
a route that answers 422 on an instance whose real answer is "this needs
Postgres". See ``docs/superpowers/specs/2026-09-09-issue-reporting-step1-
design.md`` and ``CLAUDE.md`` -> "Dual-backend discipline".

RBAC shape, same reasoning as ``app/api/semantic_feedback.py``:

* ``POST /api/issues`` and everything under ``/api/issues/*`` — **any
  signed-in caller**. Restricting "report a problem" to admins would mean
  the only people who can flag one are the ones who never hit it.
* Ownership on a single report is enforced with a 404, not a 403 — "no such
  issue you can see" rather than "forbidden", so ids are not probeable.
* ``/api/admin/issues*`` — admin only: the queue across every reporter, and
  resolving one.

The operator mirror (``app.services.issue_notifier``) runs as a
``BackgroundTasks`` job after the 201 response: the record in
``issue_reports`` is the source of truth, the webhook post is a best-effort
copy that must never slow down or fail the request that created the row.
"""

from __future__ import annotations

import json
import logging
import os
import re
import unicodedata
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from app.api._people_search import find_people
from app.auth.access import is_user_admin, require_admin
from app.auth.dependencies import get_current_user
from app.auth.super_admin import can_read_transcripts, holds_right
from app.file_response import DisconnectAwareFileResponse
from app.resource_types import ResourceType
from app.services.admin_queue_notify import refreshes_admin_queue, request_refresh
from app.services.issue_file_links import (
    LINK_PATH_PREFIX,
    SCREENSHOT_LINK_PATH_PREFIX,
    links_available,
    size_in_mb,
)
from app.utils import get_data_dir
from src import url_safety
from src.issue_answer_hold import ACTIVE_STATES as ANSWER_HOLD_ACTIVE_STATES
from src.issue_answer_hold import EFFECT_RESOLVED, is_thanks, thanks_phrases
from src.issue_connectors import SCREENSHOT_WAIT_SECONDS
from src.issue_connectors import SOURCE_SURFACE as ISSUE_CONNECTOR_SURFACE
from src.issue_duplicates import (
    MAX_DUPLICATE_REASON_CHARS,
    REFUSED_HAS_DUPLICATES,
    REFUSED_ORIGINAL_IS_DUPLICATE,
    REFUSED_ORIGINAL_RESOLVED,
    REFUSED_SAME_REPORT,
)
from src.issue_participants import MAX_PARTICIPANTS, may_see
from src.issue_privacy import AUDIT_RIGHT, TRANSCRIPT_RIGHT, issue_right, restricted_page_sql, withheld_from_sinks
from src.issue_responders import MAX_REASSIGN_REASON_CHARS, active_rubric, live_targets, responds_to, scope_for
from src.issue_triage import (
    REFUSED_CHANGED,
    REFUSED_DECLINED,
    REFUSED_NOT_TRIAGED,
    REFUSED_RELINK_PENDING,
    REFUSED_RESOLVED,
    REFUSED_RESTRICTED,
    REFUSED_SAME,
    REFUSED_TRACKER_UNAVAILABLE,
    REFUSED_WITHDRAW,
    REFUSED_WITHDRAW_PENDING,
    REFUSED_WITHDRAWN,
    resolve_responder,
)
from src.models.issue_reports import (
    ATTACHMENT_ID_RE,
    ISSUE_STATUS_ACTIVE,
    ISSUE_STATUSES,
    MAX_UPLOADS_PER_COMMENT,
    WIRE_UPLOAD_MAX_BYTES,
)
from src.models.issue_triage import DEFAULT_RESPONDER_ID
from src.repositories.issue_reports_pg import NO_CATEGORY, NO_TEAM, WAITING_TEAM, QueueFilters, QueueTeams
from src.session_analysis.failure_issues import SIGNALS_SURFACE as SESSION_ANALYSIS_SIGNALS_SURFACE
from src.session_analysis.failure_issues import SOURCE_SURFACE as SESSION_ANALYSIS_SURFACE

logger = logging.getLogger(__name__)
router = APIRouter(tags=["issues"])

_MAX_CONTEXT_BYTES = 32 * 1024
_MAX_CONTEXT_STRING = 300
_MAX_SCREENSHOT_BYTES = 3 * 1024 * 1024
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"

#: The only media types a synced attachment is served AS, and therefore the
#: only ones a browser may render in place. Everything else is handed back as
#: ``application/octet-stream`` with a download disposition.
#:
#: An allowlist rather than a blocklist of dangerous types, for the reason
#: ``issue_markdown.js`` gives at length about its own parser: the file was
#: uploaded by whoever can reach the customer's support tracker, and a
#: blocklist is only ever as complete as the last bypass somebody found.
#: ``image/svg+xml`` is deliberately ABSENT — an SVG is a document that can
#: carry script, and serving one inline on this origin would hand that script
#: the reporter's session.
#:
#: **Deliberately not the same list as ``_PREVIEW_INLINE_MEDIA``** in
#: ``collections.py`` / ``chat_session_files.py``, which those two keep
#: identical to each other on purpose. Theirs key off a trusted file
#: extension and include ``pdf``; this one tests a media-type string the
#: tracker supplied about a file an outsider uploaded, so a PDF viewer on
#: this origin is a door worth not opening, and ``avif``/``bmp`` are here
#: because a screenshot tool may produce them.
_INLINE_MEDIA_TYPES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp", "image/avif", "image/bmp"})


_MAX_LINKED_UPLOAD_BYTES = 50_000_000


def _upload_cap() -> int:
    return _MAX_LINKED_UPLOAD_BYTES if links_available() else WIRE_UPLOAD_MAX_BYTES


#: How many files may hang off one comment. A person clicking, not a tracker
#: enumerating — which is why it is nothing like the inbound ``_MAX_ATTACHMENTS``
#: (25) in ``app/api/support.py``: that one bounds what a tracker may NAME in
#: one push, a different question with a different adversary.
_MAX_UPLOADS_PER_COMMENT = MAX_UPLOADS_PER_COMMENT

#: The only ``Content-Type`` the upload route accepts, and the whole reason it
#: needs no CSRF token. See :func:`post_comment_upload`.
_UPLOAD_CONTENT_TYPE = "application/octet-stream"


#: What a refused upload says. The limit is named because people can act on
#: it: shrink a screenshot, trim a log, split a file. No alternative is
#: offered: up to the cap a file already reaches support, and past it this
#: instance knows no route that would.
def _too_large_message(cap_bytes: int) -> str:
    return f"that file is over {size_in_mb(cap_bytes)} MB, too large to attach here"


#: A media type this instance is willing to record. Deliberately narrow: the
#: value is a query parameter chosen by whoever is uploading, it is stored,
#: and it is later handed back to a browser as a ``Content-Type``. Anything
#: outside this shape becomes the generic type rather than being refused — a
#: file the reporter can still download beats a refusal over a label.
_MEDIA_TYPE_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9.+_-]{0,63}/[A-Za-z0-9][A-Za-z0-9.+_-]{0,63}\Z")

#: How long the operator mirror waits for a screenshot the client said it is
#: about to upload, before posting the summary without one. Comfortably longer
#: than a page capture (measured ~10 s on a heavy page) and far shorter than a
#: person's patience for the message to appear in chat.
_SCREENSHOT_WAIT_SEC = SCREENSHOT_WAIT_SECONDS
_SCREENSHOT_POLL_SEC = 1.0


def _issues_repo() -> Any:
    """Resolve the PG-only repo AS A DEPENDENCY.

    Not inside the handler body: FastAPI solves dependencies before it
    validates the request body, so raising here is what makes a DuckDB-backed
    instance answer the typed ``501`` rather than a ``422`` about a field it
    could never have used anyway.
    """
    from src.repositories import issue_reports_repo

    return issue_reports_repo()


class IssueCreate(BaseModel):
    """One report. Only the title is required.

    The caps are the point of declaring these at all: ``context`` is
    client-captured (browser, recent errors) and an uncapped field is an
    invitation to store megabytes of paste per row.
    """

    title: str = Field(max_length=200)
    body: str | None = Field(default=None, max_length=8000)
    kind: Literal["bug", "wrong_answer", "request", "question", "other"] = "bug"
    page_url: str | None = Field(default=None, max_length=2000)
    context: dict[str, Any] | None = None
    #: "A screenshot is coming on the follow-up PUT." Only the client knows —
    #: it has the checkbox (web) or the `--screenshot` flag (CLI) — and the
    #: operator mirror uses it to wait for the upload instead of posting a
    #: summary that promises a link the row does not have yet.
    expect_screenshot: bool = False
    screenshot_file: str | None = Field(
        default=None,
        max_length=1024,
        description=(
            "A file in the workspace of the chat conversation this request comes from, as the "
            "conversation names it (uploads/<name> or outputs/<name>), attached as the report's "
            "screenshot. PNG, JPEG, WebP or GIF, stored as a PNG of at most 3 MiB. Only for a call "
            "made from inside one of the reporter's own conversations."
        ),
    )


class CommentCreate(BaseModel):
    body: str = Field(max_length=8000)
    #: "This many files are coming on follow-up uploads." Only the client
    #: knows — it holds the picked files — and the outbound send queue is the
    #: reader: without it a worker tick cannot tell a comment awaiting its
    #: uploads from any other and mirrors it naming pictures the tracker does
    #: not have, permanently, because ``external_comment_id`` takes the row
    #: out of the queue for good. The same mechanism as ``expect_screenshot``
    #: above, counted rather than boolean.
    #:
    #: **The default of 0 is load-bearing**: three non-web callers post
    #: ``{body}`` alone (``cli/commands/issue.py``, ``cli/commands/
    #: admin_issue.py``, ``cli/mcp/server.py``), and a required field would
    #: break every one of them. Capped at the per-comment ceiling so a client
    #: cannot announce a number no upload route would ever satisfy and park
    #: its own comment until the deadline.
    attachment_count: int = Field(default=0, ge=0, le=_MAX_UPLOADS_PER_COMMENT)
    attachment_file: str | None = Field(
        default=None,
        max_length=1024,
        description=(
            "A file in the workspace of the chat conversation this request comes from, as the "
            "conversation names it (uploads/<name> or outputs/<name>), attached to the comment. "
            "Only for a call made from inside one of the author's own conversations."
        ),
    )


class IssueResolve(BaseModel):
    resolution_note: str | None = Field(default=None, max_length=4000)


class IssueAssignedResolve(IssueResolve):
    version: int = Field(description="The `triage.version` the caller read. A stale one answers 409 changed_meanwhile.")


class IssueAwaitingReporter(BaseModel):
    waiting: bool = Field(
        default=True,
        description="True marks an open report as waiting on its reporter; false takes that back and reopens it.",
    )


class IssueAssignedAwaitingReporter(IssueAwaitingReporter):
    version: int = Field(description="The `triage.version` the caller read. A stale one answers 409 changed_meanwhile.")


class IssueUnlinkExternal(BaseModel):
    """Why this report is being released from its external tracker.

    Required, and the only field: clearing the key hands the report's status
    back to the local Resolve, so it has to be a deliberate act with
    something on the audit trail explaining it — not a convenience. The cap
    is generous because the useful answers ("the tracker was decommissioned",
    "the sender filed this against the wrong report") are sentences.
    """

    reason: str = Field(max_length=500)


class IssueReassign(BaseModel):
    to: str = Field(
        max_length=64,
        description="The rubric id of the responder to move the report to; `default` for the coordinators.",
    )
    reason: str = Field(max_length=MAX_REASSIGN_REASON_CHARS, description="Why it moves. Required; staff-only.")
    version: int = Field(description="The `triage.version` the caller read. A stale one answers 409 changed_meanwhile.")


class IssueResponderRef(BaseModel):
    id: str
    name: str
    kind: str


class IssueReassignResult(BaseModel):
    number: int
    version: int
    responder: IssueResponderRef
    withdrawn_key: str | None = Field(
        default=None, description="The support tracker key this move withdrew the report from, when it did."
    )
    relinked_key: str | None = Field(
        default=None,
        description="The released support tracker key this move sent the report back from, when it did: support "
        "reopens that ticket or opens a follow-up, and the report is linked to the key it answers.",
    )


class IssueDuplicateMark(BaseModel):
    of: str = Field(
        min_length=1, max_length=64, description="The original report: its number (`#12` or `12`) or its id."
    )
    reason: str = Field(
        max_length=MAX_DUPLICATE_REASON_CHARS,
        description="Why it is a duplicate. Required; staff-only. Sent to the support tracker when it withdraws the "
        "duplicate, so it is kept short enough to arrive whole.",
    )
    version: int = Field(description="The `triage.version` the caller read. A stale one answers 409 changed_meanwhile.")


class IssueReportRef(BaseModel):
    id: str
    number: int


class IssueDuplicateOf(BaseModel):
    id: str | None = Field(default=None, description="The original's id; left out when the caller cannot open it.")
    number: int
    can_open: bool = Field(default=True, description="The caller can open the original.")


class IssueDuplicateLeftOut(BaseModel):
    user_id: str
    email: str | None = None
    reason: str = Field(
        description="`limit` (the original already had 20 participants) or `no_access` (they cannot see it)."
    )


class IssueDuplicateResult(BaseModel):
    number: int
    version: int
    duplicate_of: IssueReportRef
    withdrawn_key: str | None = Field(
        default=None, description="The support tracker key the duplicate was withdrawn from, when it was."
    )
    added: list[str] = Field(description="User ids who joined the original as participants.")
    left_out: list[IssueDuplicateLeftOut] = Field(
        description="People of the duplicate who did not join the original, and why."
    )


class IssueResponderMoveView(BaseModel):
    move: str
    from_name: str | None = None
    to_name: str
    to_kind: str
    confidence: float | None = None
    reason: str | None = None
    actor: str | None = Field(
        default=None, description="Who made the move: an Agnes user's name, or their email when they have none."
    )
    actor_email: str | None = Field(default=None, description="The email of the Agnes user in `actor`.")
    actor_source: Literal["agnes", "support_tracker", "issue_connector"] | None = Field(
        default=None,
        description="Where `actor` comes from: an Agnes user, a name the support tracker sent (who declined), "
        "or the Issue Connector that answered or passed the report on.",
    )
    from_support: bool = Field(
        default=False, description="The move came from the support tracker: a decline, or its resolve or reopen."
    )
    related_number: int | None = Field(
        default=None,
        description="The other report a `duplicate` move names (the original) or a `duplicate_received` move names "
        "(the duplicate).",
    )
    created_at: datetime


class IssueWithdrawalView(BaseModel):
    """The report's withdraw from the support tracker: `sending` until the tracker answers, then `answered` with its
    `outcome` (`withdrawn`, `declined`, `already_resolved`, `already_closed`), or `refused` with the tracker's
    `error`."""

    key: str
    state: str
    outcome: str | None = None
    error: str | None = None
    released_at: datetime
    answered_at: datetime | None = None


class IssueRelinkView(BaseModel):
    """The report's last send back to the support tracker: `sending` until the tracker answers, then `answered` with
    the key it linked (`answered_key`, the same ticket reopened or a follow-up), or `refused` with the tracker's
    `error`."""

    from_key: str
    state: str
    answered_key: str | None = None
    error: str | None = None
    relinked_at: datetime
    answered_at: datetime | None = None


DuplicateRefusal = Literal[
    "not_triaged", "report_resolved", "has_duplicates", "relink_pending", "withdraw_not_available"
]


class IssueTriageView(BaseModel):
    """Who has the report and how it got there. Only the report's responders and admins get it."""

    state: str
    version: int
    responder: IssueResponderRef | None = None
    moves: list[IssueResponderMoveView]
    reassign_to: list[IssueResponderRef]
    withdraws: bool = Field(
        default=False,
        description="Reassigning it now to a group or the coordinators withdraws it from the support tracker.",
    )
    withdrawal: IssueWithdrawalView | None = None
    relinks: bool = Field(
        default=False,
        description="Reassigning it now to the support tracker sends it to support again: support reopens its ticket, or "
        "opens a new one.",
    )
    relink: IssueRelinkView | None = None
    marks_duplicate: bool = Field(
        default=False, description="The caller can mark it a duplicate of another report now."
    )
    duplicate_refusal: DuplicateRefusal | None = Field(
        default=None,
        description="Why it cannot be marked a duplicate now: the `409` the mark would answer. Null when it can.",
    )


class IssueQueueRow(BaseModel):
    """One report, as both ``GET /api/admin/issues`` (every reporter) and
    ``GET /api/issues/mine`` (the caller's own) return it."""

    id: str
    number: int
    title: str
    body: str | None = None
    kind: str
    status: str
    created_by: str
    created_by_email: str | None = None
    source_surface: str
    page_url: str | None = None
    context_json: dict[str, Any] | None = None
    screenshot_path: str | None = None
    created_at: datetime
    updated_at: datetime
    last_activity_at: datetime
    resolved_at: datetime | None = None
    resolved_by: str | None = None
    resolution_note: str | None = None
    webhook_delivered_at: datetime | None = None
    external_key: str | None = None
    external_filed_at: datetime | None = None
    external_error: str | None = None
    external_category: str | None = None
    external_updated_at: datetime | None = None
    external_replies_closed: bool = False
    external_key_history: list[str] = []
    next_attempt_at: datetime
    external_attempts: int
    screenshot_expected: bool
    removed_attachment_ids: list[str] | None = None
    comment_count: int


class IssueSharedQueueRow(IssueQueueRow):
    created_by_deleted: bool | None = Field(
        default=None, description="The report points to a reporter account that no longer exists."
    )


class IssueCommentVia(BaseModel):
    name: str = Field(description="The Issue Connector the comment or report came through.")


class IssueVia(IssueCommentVia):
    connector_id: str
    thread_url: str | None = Field(default=None, description="The web address of the connector's thread, when known.")


class IssueExternalReporter(BaseModel):
    name: str = Field(description="The name the connector gave for a poster who matched no user of this instance.")


class IssueStaffQueueRow(IssueSharedQueueRow):
    created_by_name: str | None = Field(
        default=None, description="The reporter's name on their account, when it has one; `created_by_email` otherwise."
    )
    via: IssueVia | None = Field(
        default=None, description="The Issue Connector whose thread the report is linked to, while connectors are on."
    )
    external_reporter: IssueExternalReporter | None = Field(
        default=None,
        description="Who filed it through an Issue Connector when they matched no user here. Staff and admins only.",
    )
    responder: IssueResponderRef | None = Field(
        default=None,
        description="The responder that holds the report, while issue triage and responder queues are on; "
        '`{"id": "~triage", "name": "Waiting for triage", "kind": "waiting"}` while it waits for '
        "triage; null for a report triage never saw or that was resolved while it waited, and for a caller who "
        "is neither its responder nor an admin.",
    )


class IssueCommentUpload(BaseModel):
    """A file attached to a comment; ``deletable`` says whether the caller may remove it."""

    model_config = ConfigDict(extra="allow")

    id: str
    comment_id: str
    filename: str
    media_type: str
    size_bytes: int
    created_at: datetime
    sent: bool
    removed: bool
    deletable: bool = False


class IssueAttachmentRef(BaseModel):
    id: str
    filename: str


class IssueComment(BaseModel):
    """One comment in a report's thread, with the files uploaded onto it.

    The three attachment lists name files support attached that the thread
    cannot show, by the tracker id in their URL. ``removed_attachments``:
    support removed the file. ``unavailable_attachments``: the instance
    stopped trying to fetch it. ``pending_attachments``: it has not been
    fetched yet. A file is in at most one list, removed first.
    """

    model_config = ConfigDict(extra="allow")

    id: str
    issue_id: str
    author_id: str | None = None
    author_email: str | None = None
    author_display_name: str | None = None
    author_deleted: bool | None = Field(
        default=None, description="The comment points to an author account that no longer exists."
    )
    author_kind: str
    author_team: str | None = Field(
        default=None,
        description="The responder team a staff reply was written for, when the report had one; null otherwise.",
    )
    body: str
    created_at: datetime
    uploads: list[IssueCommentUpload] = []
    removed_attachments: list[IssueAttachmentRef] = []
    unavailable_attachments: list[IssueAttachmentRef] = []
    pending_attachments: list[IssueAttachmentRef] = []
    via: IssueCommentVia | None = Field(default=None, description="Set when an Issue Connector posted the comment.")
    automated: bool = Field(
        default=False,
        description="True for the answer-first connector's automated answer to the report or a follow-up answer.",
    )


class IssueParticipantView(BaseModel):
    user_id: str
    email: str | None = None
    name: str | None = None
    active: bool = True
    added_by: str | None = None
    added_by_name: str | None = None
    added_by_email: str | None = None
    added_at: datetime
    source: str = Field(default="agnes", description="`agnes`, or `support_tracker` for someone support added.")
    you: bool = False


class IssueParticipantsView(BaseModel):
    """Who takes part in the report besides the reporter, and what the caller may change.

    ``can_invite`` and ``can_remove`` hold for the reporter, a responder of the report and an admin;
    ``you`` marks the caller's own row, which they can always leave."""

    people: list[IssueParticipantView]
    max: int
    can_invite: bool
    can_remove: bool


class IssueParticipantEventView(BaseModel):
    event: str = Field(
        description="`added`, `removed` (by someone else), `left` (the participant themselves), `skipped` (support "
        "listed someone this report did not take) or `not_on_ticket` (support has no account for them)."
    )
    user_id: str | None = None
    email: str | None = None
    name: str | None = None
    actor_id: str | None = None
    actor_name: str | None = None
    actor_email: str | None = None
    source: str = "agnes"
    reason: str | None = Field(
        default=None, description="Why a `skipped` person was not added: `not_a_user`, `limit` or `no_access`."
    )
    at: datetime


class SessionAnalysisConversation(BaseModel):
    source: str
    thread_id: str
    ended_at: str
    href: str


class IssueAnswerHoldConnector(BaseModel):
    id: str
    name: str


class IssueAnswerHold(BaseModel):
    """The report's automated-answer hold. `state` and `can_escalate` are for everyone who sees the report; the
    rest is for its responders and admins."""

    state: Literal["answering", "solved", "routed", "resolved", "closed"]
    can_escalate: bool = Field(
        description="Whether the caller can ask for a person now (`POST /api/issues/{id}/escalate`): the reporter or "
        "a participant, while the report waits for an automated answer or on its reporter after one."
    )
    connector: IssueAnswerHoldConnector | None = None
    answer_by: datetime | None = None
    resolve_after: datetime | None = None
    outcome: str | None = None


class IssueDetail(IssueStaffQueueRow):
    """One report and its comment thread, as ``GET /api/issues/{id}`` returns it.

    ``participant_history`` (every add and removal) is set only for the report's responders and admins."""

    model_config = ConfigDict(extra="allow")

    comments: list[IssueComment]
    max_upload_bytes: int
    replies_open: bool = True
    triage: IssueTriageView | None = None
    participants: IssueParticipantsView | None = None
    participant_history: list[IssueParticipantEventView] | None = None
    duplicate_of: IssueDuplicateOf | None = Field(
        default=None, description="The original report, when this one was marked its duplicate: tracked there."
    )
    awaiting_reporter: Literal["mark", "undo"] | None = Field(
        default=None,
        description="What the caller can do now with the report waiting on its reporter: `mark` an open report, "
        "`undo` one that waits. Null when neither: not staff, the support tracker holds it, or it is resolved.",
    )
    session_analysis_conversations: list[SessionAnalysisConversation] | None = Field(
        default=None,
        description="For a report session analysis filed without conversation links, the conversations behind it, "
        "newest first, up to `session_analysis.failure_issues.max_sessions_per_update`. Only for a caller with "
        "Transcript access; null otherwise.",
    )
    answer_hold: IssueAnswerHold | None = Field(
        default=None,
        description="The report's automated-answer hold; null without one.",
    )


class IssueParticipantAdd(BaseModel):
    email: str = Field(min_length=3, max_length=320, description="The email of a user of this instance.")


class IssueParticipantAdded(BaseModel):
    added: bool = Field(description="False when the user already took part in the report.")
    participant: IssueParticipantView


class IssuePersonMatch(BaseModel):
    user_id: str
    email: str
    name: str | None = None


class IssuePeopleSearchResponse(BaseModel):
    data: list[IssuePersonMatch]


class IssueQueueTruncated(BaseModel):
    limit: int
    total: int


class IssueMirrorGap(BaseModel):
    name: str
    why: str


class IssueQueueFacetValue(BaseModel):
    value: str
    label: str | None = None
    count: int


class IssueQueueEnvelope(BaseModel):
    """``_envelope``'s shape, shared by the admin queue and a caller's own
    ``/api/issues/mine`` list. ``categorizes`` says whether the Category
    column can ever fill on this instance; ``null`` means unknown.
    ``mirror_gap`` is set on the admin queue only: the settings that stop
    reports reaching an external support tracker while reports are waiting
    to go out. ``facets`` is set on the first page when asked for: per
    filter, how many reports each value would show with every other filter
    kept."""

    data: list[IssueQueueRow]
    count: int
    truncated: IssueQueueTruncated | None = None
    categorizes: bool | None = None
    mirror_gap: list[IssueMirrorGap] | None = None
    responder_queue: bool | None = None
    facets: dict[str, list[IssueQueueFacetValue]] | None = None


class IssueSharedQueueEnvelope(IssueQueueEnvelope):
    data: list[IssueSharedQueueRow]


class IssueStaffQueueEnvelope(IssueQueueEnvelope):
    data: list[IssueStaffQueueRow]


def _err(status: int, code: str, message: str, hint: str | None = None) -> HTTPException:
    detail: dict[str, Any] = {"error": code, "message": message}
    if hint:
        detail["hint"] = hint
    return HTTPException(status_code=status, detail=detail)


_REPLIES_CLOSED_MESSAGE = "This report is closed. If you still need help, report a new problem."


def _replies_closed() -> HTTPException:
    return _err(409, "replies_closed", _REPLIES_CLOSED_MESSAGE)


def _replies_open(row: dict) -> bool:
    from src.repositories.issue_reports_pg import takes_replies

    return takes_replies(
        closed=bool(row.get("external_replies_closed")),
        external_key=row.get("external_key"),
        follow_up=True,
    )


def _marked_duplicate(n: int) -> HTTPException:
    return _err(
        409,
        "marked_duplicate",
        f"This report is a duplicate of #{n}, where it is tracked. Reply there.",
        hint=f"agnes issue comment {n} '<text>'",
    )


def _add_comment(repo: Any, issue_id: str, **fields: Any) -> dict:
    from src.repositories.issue_reports_pg import IssueMarkedDuplicate, IssueRepliesClosed

    try:
        return repo.add_comment(
            issue_id,
            replies_on_closed=True,
            reopens_awaiting=True,
            thanks=not fields.get("attachments_expected") and is_thanks(fields["body"], thanks_phrases()),
            **fields,
        )
    except IssueMarkedDuplicate as duplicate:
        raise _marked_duplicate(duplicate.original_number) from None
    except IssueRepliesClosed:
        raise _replies_closed() from None


def _create_upload(repo: Any, **fields: Any) -> dict | None:
    from src.repositories.issue_reports_pg import IssueMarkedDuplicate, IssueRepliesClosed

    try:
        return repo.create_upload(**fields)
    except IssueRepliesClosed as closed:
        (upload_dir(fields["issue_id"]) / fields["upload_id"]).unlink(missing_ok=True)
        if isinstance(closed, IssueMarkedDuplicate):
            raise _marked_duplicate(closed.original_number) from None
        raise _replies_closed() from None


def _clean(value: str | None) -> str | None:
    """Trim; treat whitespace-only as absent."""
    if value is None:
        return None
    s = value.strip()
    return s or None


#: The URL schemes a stored ``page_url`` may carry.
#:
#: The field is rendered as the drawer's "Page" anchor, in the signed-in
#: session of whoever opens the report — the admin queue at ``/admin/issues``
#: and the reporter's own ``/me/issues``, which share one ``renderContext``
#: (``js/issue_pages.js``) outside its ``IS_ADMIN`` branch. And it is
#: client-supplied on every write path that reaches it: the web dialog
#: fills it from ``window.location.href``, but ``POST /api/issues`` is what
#: the MCP ``report_issue`` tool and ``agnes issue report`` call, with
#: whatever the caller passed. That renderer refuses an unsafe destination
#: too (``safeUrl`` in ``js/issue_markdown.js``). Refusing here as well is
#: not the same guard twice: it is what keeps the scheme out of the ROW, and
#: the row has two readers that are not that renderer — the operator webhook
#: mirror (``app.services.issue_notifier``) and the support forwarder
#: (``app.services.support_sender``), each of which hands the URL to a chat
#: client or an external tracker that links it under rules neither of them
#: controls.
#:
#: Same answer as ``safeUrl``, deliberately: http, https, mailto, or no
#: scheme at all, which is a path relative to this instance. See
#: ``src.url_safety``'s module docstring for why a protocol-relative
#: ``//host`` and its backslash spellings are refused with the script
#: schemes. This module and ``safeUrl`` cannot share a definition across the
#: language boundary, so what they share instead is the corpus that judges
#: them: ``tests/helpers/unsafe_urls.py`` drives both (#2664).
_PAGE_LINK = url_safety.PAGE_LINK


def _page_url(value: str | None) -> str | None:
    """Trimmed ``page_url``, or a typed 400 when the drawer could not link it.

    Refused rather than quietly nulled. The caller believes they attached the
    page the problem is on, and a 201 that silently dropped it is worse for
    them than an error naming what to send: a CLI user re-runs, and an agent
    reading the typed code retries without the field. It is also what the
    rest of this endpoint does with a value it cannot accept
    (``context_too_large``).

    The probe is thrown away and the ORIGINAL is what gets stored — stripping
    for real would rewrite legitimate destinations."""
    url = _clean(value)
    if url is None:
        return None
    if not url_safety.classify(url, _PAGE_LINK).ok:
        raise _err(
            400,
            "invalid_page_url",
            "page_url must be http, https, mailto, or a path relative to this instance",
            "it is rendered as a link in the issue drawer, so a destination that cannot be one is not stored",
        )
    return url


def _cap_context(ctx: dict[str, Any] | None) -> dict[str, Any] | None:
    """Truncate every string leaf to 300 chars, refuse >32 KB after capping.

    Client-supplied, so shape is not trusted: anything that is not a dict
    becomes ``None`` rather than raising — a malformed ``context`` is not
    worth failing the whole report over.
    """
    if not isinstance(ctx, dict):
        return None

    def cap(v: Any) -> Any:
        if isinstance(v, str):
            return v if len(v) <= _MAX_CONTEXT_STRING else v[:_MAX_CONTEXT_STRING]
        if isinstance(v, dict):
            return {str(k)[:64]: cap(x) for k, x in list(v.items())[:64]}
        if isinstance(v, list):
            return [cap(x) for x in v[:50]]
        return v

    capped = cap(ctx)
    # Encoded bytes, not code points: the cap is named in bytes and one
    # emoji is four of them, so counting characters accepted payloads several
    # times over the promised limit (#2402).
    if len(json.dumps(capped, default=str).encode("utf-8")) > _MAX_CONTEXT_BYTES:
        raise _err(400, "context_too_large", "context must be under 32 KB after truncation")
    return capped


def _server_context(request: Request) -> dict[str, Any]:
    from app.logging_config import request_id_var
    from app.version import APP_VERSION

    return {
        "app_version": APP_VERSION,
        "app_commit": os.environ.get("AGNES_COMMIT_SHA", "unknown"),
        # `RequestIdMiddleware` binds the per-request id into this ContextVar
        # (never `request.state`) so it also propagates into BackgroundTasks —
        # see `app/job_correlation.py` for the same read pattern.
        "request_id": request.headers.get("x-request-id") or request_id_var.get(),
    }


def _surface(request: Request) -> str:
    kind = (request.headers.get("x-agnes-client") or "").lower()
    return kind if kind in ("cli", "mcp") else "web"


def _public_base_url(request: Request) -> str:
    try:
        from app.instance_config import get_public_link_base

        configured = get_public_link_base()
    except Exception:  # noqa: BLE001 - a missing/broken config must not fail the mirror
        configured = ""
    return configured or str(request.base_url).rstrip("/")


def _reporter(user: Any) -> tuple[str, str | None]:
    """Who is filing, as ``(user_id, email)`` — never index ``user`` directly.

    ``get_current_user`` hands back EITHER a user dict OR one of the frozen
    restricted principals (``app/auth/session_principal.py``), returned
    verbatim precisely because they are not dicts. Every route in this module
    goes through here, so a sandboxed caller gets a decision rather than a
    ``TypeError`` on ``user["id"]`` — which is what the in-sandbox
    ``report_issue`` tool used to hit, i.e. the one path this whole channel
    was built for (#2402).

    A principal that carries exactly one human is attributed to that human;
    one that carries none has no single reporter and is refused:

    * ``AgentPrincipal`` -> its CALLER (C2.3), the person whose turn is
      running, falling back to the owner for a single-owner agent. This is
      the agent-offers-to-file case.
    * ``DataAppViewerPrincipal`` -> refused. It is deliberately the narrowest
      principal (no internal-table carve-out, #2383), and ``agnes_issues`` is
      an internal table; widening it here would quietly undo that decision.
    """
    if isinstance(user, dict):
        uid = user.get("id")
        if not uid:
            raise _err(403, "reporter_unidentified", "This credential has no user identity to file a report under.")
        return uid, user.get("email")

    from app.auth.session_principal import AgentPrincipal, ChannelAnswerPrincipal

    if isinstance(user, AgentPrincipal):
        return (user.caller_user_id or user.owner_user_id, user.caller_email or user.owner_email)
    if isinstance(user, ChannelAnswerPrincipal) and len(user.participant_user_ids) == 1:
        return user.participant_user_ids[0], (user.participant_emails[0] if user.participant_emails else None)
    raise _err(
        403,
        "reporter_unidentified",
        "This session has no single person to file the report as.",
        hint='File it from your own account: agnes issue report "<what is wrong>"',
    )


def _is_admin(user: Any) -> bool:
    """Restricted principals are never admin — the admin seam denies them
    outright, so asking ``is_user_admin`` about the human behind one would
    hand an agent its owner's authority."""
    if not isinstance(user, dict):
        return False
    return bool(is_user_admin(user.get("id")))


def _reads_session_analysis_issues(user: Any) -> bool:
    return isinstance(user, dict) and can_read_transcripts(user["id"])


def _withheld_surface(user: Any) -> str | None:
    return None if _reads_session_analysis_issues(user) else SESSION_ANALYSIS_SURFACE


def _holds_issue_right(user: Any, right: str) -> bool:
    return isinstance(user, dict) and holds_right(user["id"], ResourceType(right))


def _withheld_pages(user: Any) -> str | None:
    missing = tuple(right for right in (TRANSCRIPT_RIGHT, AUDIT_RIGHT) if not _holds_issue_right(user, right))
    return restricted_page_sql(missing, "r.page_url") if missing else None


def withheld_filters(user: Any) -> dict[str, str | None]:
    return {"exclude_surface": _withheld_surface(user), "exclude_pages": _withheld_pages(user)}


def _is_withheld(row: dict, user: Any) -> bool:
    right = issue_right(row)
    if right is None:
        return False
    reporter = user.get("id") if isinstance(user, dict) else None
    if row.get("source_surface") != SESSION_ANALYSIS_SURFACE and reporter and row.get("created_by") == reporter:
        return False
    return not _holds_issue_right(user, right)


def _responds_to(row: dict, user: Any) -> bool:
    rubric = active_rubric()
    if rubric is None or not isinstance(user, dict):
        return False
    from src.repositories import issue_triage_repo

    return responds_to(user, issue_triage_repo().get(row["id"]), rubric)


def _not_found(issue_ref: str) -> HTTPException:
    return _err(404, "issue_not_found", f"No issue {issue_ref!r} you can see.", hint="List yours: agnes issue list")


def _participates(repo: Any, row: dict, user_id: str) -> bool:
    return bool(repo.is_participant(row["id"], user_id))


def _responder_team(row: dict) -> str | None:
    try:
        rubric = active_rubric()
        if rubric is None:
            return None
        from src.repositories import issue_triage_repo

        triage = issue_triage_repo().get(row["id"])
        if triage is None or triage.get("responder_kind") != "group":
            return None
        return resolve_responder(rubric, triage.get("responder_id")).name
    except Exception:
        logger.warning("issue %s: could not name the responder team of a reply", row.get("id"), exc_info=True)
        return None


def _staffs(row: dict, user: Any) -> bool:
    return _is_admin(user) or _responds_to(row, user)


def _owned_or_admin(repo: Any, issue_ref: str, user: Any) -> dict:
    """404 (not 403) for someone else's issue: ids must not be probeable."""
    reporter_id, _ = _reporter(user)
    row = repo.get(issue_ref)
    if (
        row is None
        or (row["created_by"] != reporter_id and not _staffs(row, user) and not _participates(repo, row, reporter_id))
        or _is_withheld(row, user)
    ):
        raise _not_found(issue_ref)
    return row


def _sees(repo: Any, issue_ref: str, user: Any) -> bool:
    try:
        _owned_or_admin(repo, issue_ref, user)
    except HTTPException:
        return False
    return True


def _queues_off() -> HTTPException:
    return _err(404, "not_found", "Responder queues are off on this instance.")


def _staffed(repo: Any, issue_ref: str, user: Any) -> tuple[dict, dict | None]:
    rubric = active_rubric()
    if rubric is None:
        raise _queues_off()
    row = repo.get(issue_ref)
    if row is None or _is_withheld(row, user):
        raise _not_found(issue_ref)
    from src.repositories import issue_triage_repo

    triage = issue_triage_repo().get(row["id"])
    if not (_is_admin(user) or responds_to(user, triage, rubric)):
        raise _not_found(issue_ref)
    return row, triage


def _is_comment_author(comment: dict | None, user: Any) -> bool:
    """Whether ``user`` wrote ``comment``: whose its files are.

    One rule for three places — attaching a file, deleting one, and whether
    the thread offers the delete — so the page cannot offer what the route
    refuses.
    """
    if not comment:
        return False
    author_id, _ = _reporter(user)
    return str(comment.get("author_id") or "") == str(author_id)


_CHAT_FILE_HINT = "name it as the conversation sees it, for example uploads/<name> or outputs/<name>"


def _chat_file_not_found(rel_path: str) -> HTTPException:
    return _err(404, "chat_file_not_found", f"No file {rel_path!r} in this conversation.", _CHAT_FILE_HINT)


async def _chat_file_bytes(
    request: Request, user: Any, rel_path: str, max_bytes: int, too_large: HTTPException
) -> bytes:
    import anyio

    from app.api.chat_session_files import SessionFileTooLarge, read_session_file_bytes
    from app.auth.session_binding import request_chat_session_id
    from src.repositories import chat_session_repo

    chat_id = request_chat_session_id(request, user)
    if not chat_id:
        raise _err(
            400,
            "not_in_a_chat",
            "a file from a chat conversation can only be attached by a call made inside that conversation",
            "outside a chat, attach a local file: agnes issue report --screenshot <file>",
        )
    _, reporter_email = _reporter(user)
    session = await anyio.to_thread.run_sync(lambda: chat_session_repo().get_session(chat_id))
    owner_email = str(getattr(session, "user_email", "") or "")
    if not reporter_email or owner_email.casefold() != reporter_email.casefold():
        raise _chat_file_not_found(rel_path)
    try:
        data = await read_session_file_bytes(request, session, rel_path, max_bytes)
    except SessionFileTooLarge:
        raise too_large from None
    except HTTPException as exc:
        if exc.status_code != 400:
            raise
        raise _err(400, "invalid_chat_file", str(exc.detail), _CHAT_FILE_HINT) from None
    if not data:
        raise _chat_file_not_found(rel_path)
    return data


def _screenshot_too_large() -> HTTPException:
    return _err(413, "screenshot_too_large", "screenshot must be under 3 MiB")


async def _chat_screenshot(request: Request, user: Any, rel_path: str) -> bytes:
    data = await _chat_file_bytes(request, user, rel_path, _MAX_SCREENSHOT_BYTES, _screenshot_too_large())
    return await screenshot_png(data)


async def screenshot_png(data: bytes) -> bytes:
    import anyio

    from src.images.png import NotAnImage, as_png

    try:
        png = await anyio.to_thread.run_sync(lambda: as_png(data))
    except NotAnImage:
        raise _err(400, "screenshot_not_image", "screenshot must be a PNG, JPEG, WebP or GIF image") from None
    if len(png) > _MAX_SCREENSHOT_BYTES:
        raise _screenshot_too_large()
    return png


async def _chat_attachment(request: Request, user: Any, rel_path: str) -> tuple[str, bytes]:
    cap = _upload_cap()
    data = await _chat_file_bytes(request, user, rel_path, cap, _err(413, "upload_too_large", _too_large_message(cap)))
    return normalize_upload_filename(rel_path.rsplit("/", 1)[-1]), data


def _attach_screenshot(repo: Any, issue_id: str, png: bytes) -> None:
    publish_bytes(_screenshot_dir(issue_id), "screenshot.png", png)
    repo.set_screenshot(issue_id, f"issues/{issue_id}/screenshot.png")


async def streamed_screenshot(request: Request) -> bytes:
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > _MAX_SCREENSHOT_BYTES:
            raise _screenshot_too_large()
        chunks.append(chunk)
    return await screenshot_png(b"".join(chunks))


def expected_screenshot_refusal(repo: Any, issue_id: str) -> str | None:
    from app.services.support_sender import SCREENSHOT_ACCEPT_SECONDS

    return repo.expected_screenshot_refusal(issue_id, within_seconds=SCREENSHOT_ACCEPT_SECONDS)


def store_expected_screenshot(repo: Any, issue_id: str, png: bytes) -> str | None:
    from app.services.support_sender import SCREENSHOT_ACCEPT_SECONDS

    return repo.set_expected_screenshot(
        issue_id,
        f"issues/{issue_id}/screenshot.png",
        lambda: publish_bytes(_screenshot_dir(issue_id), "screenshot.png", png),
        within_seconds=SCREENSHOT_ACCEPT_SECONDS,
    )


def _store_chat_upload(repo: Any, issue_id: str, comment_id: str, filename: str, data: bytes) -> dict:
    import mimetypes

    upload_id = uuid4().hex
    publish_bytes(upload_dir(issue_id), upload_id, data)
    upload = _create_upload(
        repo,
        upload_id=upload_id,
        comment_id=comment_id,
        issue_id=issue_id,
        filename=filename,
        media_type=_declared_media_type(mimetypes.guess_type(filename)[0]),
        size_bytes=len(data),
        stored_path=upload_rel_path(issue_id, upload_id),
        max_uploads=_MAX_UPLOADS_PER_COMMENT,
    )
    if upload is None:
        (upload_dir(issue_id) / upload_id).unlink(missing_ok=True)
        raise _too_many_uploads()
    return {**upload, "sent": False, "removed": False, "deletable": True}


_FENCE_TRIES = 10
_FENCE_PAUSE_SECONDS = 0.3
_FENCED = {
    "sent": (409, "already_sent", "the comment has gone on to the support tracker without this file"),
    "refused": (409, "comment_refused", "the support tracker refused the comment, so this file cannot follow it"),
    "claimed": (409, "comment_sending", "the comment is being sent right now; retry in a few seconds"),
}


async def _record_upload(repo: Any, fenced: bool, discard: Any, **fields: Any) -> dict | None:
    import anyio

    from src.repositories.issue_reports_pg import UploadFenced

    for attempt in range(_FENCE_TRIES):
        try:
            return await run_in_threadpool(lambda: _create_upload(repo, fenced=fenced, **fields))
        except UploadFenced as refused:
            if refused.reason != "claimed" or attempt == _FENCE_TRIES - 1:
                await run_in_threadpool(discard)
                raise _err(*_FENCED[refused.reason]) from None
        try:
            await anyio.sleep(_FENCE_PAUSE_SECONDS)
        except BaseException:
            with anyio.CancelScope(shield=True):
                await run_in_threadpool(discard)
            raise
    return None


def _too_many_uploads() -> HTTPException:
    return _err(
        400,
        "too_many_uploads",
        f"a comment may carry at most {_MAX_UPLOADS_PER_COMMENT} files",
        "post another comment for the rest",
    )


def attachment_dir(issue_id: str) -> Path:
    """Where one report's fetched support attachments live.

    **Exported, and this module owns it**, for the reason
    ``support_sender._read_screenshot`` already states about ``_screenshot_dir``:
    re-deriving the layout in the writer would encode it twice and fail
    silently the day it moves. The sender imports this rather than rebuilding
    ``${DATA_DIR}/issues/<id>/attachments`` for itself.
    """
    return _screenshot_dir(issue_id) / "attachments"


def attachment_rel_path(issue_id: str, attachment_id: str) -> str:
    """What goes in ``issue_comment_attachments.stored_path``.

    Beside the directory it describes, so the string and the path cannot drift
    into disagreeing about the same file.
    """
    return f"issues/{issue_id}/attachments/{attachment_id}"


def _serve_stored_file(
    directory: Path, file_id: str, *, filename: Any, media_type: Any, download_only: bool = False
) -> FileResponse:
    """Stream one stored file on an issue, or refuse with a 404.

    **One security contract, one copy.** The id re-validation, the path
    containment, the ``_INLINE_MEDIA_TYPES`` allowlist that decides inline
    versus download, and the four headers below are a single decision about
    files chosen by people outside this instance — a tracker's user in one
    direction, the reporter in the other. They were written out twice, and the
    next hardening (a ``Cross-Origin-Resource-Policy``, an added or removed
    inline type) would have had to find both copies with no test tying them
    together.

    What the two callers keep is everything above this line: which table they
    read, which report they authorized against, and which directory the bytes
    are in. That is where their difference actually lives.

    **The id is re-validated HERE**, at the point where an outside-chosen
    string is appended to a directory, although both callers store only ids
    their own writer produced. That is the implicit coupling the security
    playbook says not to rely on ("validate AND realpath-contain"), and it
    costs one regex.

    404 covers three states on purpose — no such file, bytes not here yet, and
    a file that could not be fetched at all. They are one answer to a reader
    (the picture is not here), and the page says which by rendering the
    filename in the image's place rather than by reading a status code.
    """
    if not ATTACHMENT_ID_RE.match(file_id):
        raise _err(404, "issue_not_found", "no such attachment on this issue")
    # The directory helpers already resolve and contain; appending a name the
    # shared pattern has just cleared cannot leave that directory.
    path = directory / file_id
    if not path.is_file():
        raise _err(404, "issue_not_found", "attachment file is missing")

    # Never the stored string verbatim: an allowlisted image type, or the
    # generic one. A media type is a browser instruction, and this one was
    # chosen by whoever uploaded the file.
    resolved = _declared_media_type(media_type)
    inline = resolved in _INLINE_MEDIA_TYPES and not download_only
    response = DisconnectAwareFileResponse(
        path,
        media_type=resolved if inline else "application/octet-stream",
        headers={
            "Content-Disposition": _content_disposition(filename, inline=inline),
            # The load-bearing one: the media type is a string somebody
            # outside this instance chose about a file they uploaded, so a
            # browser must not be free to decide it knows better.
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "SAMEORIGIN",
            # **`no-cache`, not `no-store`, and the difference is one fetch per
            # image per drawer open.** These bytes are immutable: each file is
            # written once under an id nothing rewrites. `no-store` would
            # re-download every screenshot in a thread every time it is
            # opened. `no-cache` still revalidates on each view — the response
            # stays private and the check still runs — and `FileResponse`
            # answers a matching `If-None-Match` with a 304. `get_screenshot`
            # keeps `no-store` correctly: it serves a fixed filename that a
            # re-upload really does replace.
            "Cache-Control": "private, no-cache",
            "Content-Security-Policy": "frame-ancestors 'self'; object-src 'none'; base-uri 'none'",
        },
    )
    if download_only:
        response.headers.update(
            {
                "X-Frame-Options": "DENY",
                "Cache-Control": "private, no-store",
                "Content-Security-Policy": "default-src 'none'; sandbox",
                "Referrer-Policy": "no-referrer",
            }
        )
    return response


@contextmanager
def publishing(directory: Path, name: str) -> Iterator[Path]:
    """Put one file in place so no reader ever sees half of it.

    Yields a uniquely-named neighbour to write into, then renames it over the
    live name. ``os.replace`` is atomic within a filesystem, so a reader
    holding the final path open — the serve routes below, or an operator
    following a webhook link — sees the whole old file or the whole new one,
    never the half-written bytes a direct overwrite exposes when a replacement
    lands mid-read (#2402). Anything raised inside unlinks the partial file
    and propagates.

    **Exported, and this module owns it**, for the reason ``attachment_dir``
    is: the temp-name scheme and the "never leave a ``.part`` behind" contract
    had three copies — ``put_screenshot``, the upload route, and
    ``support_sender._store_attachment_bytes``. A hardening applied to one of
    them (an ``fsync`` before the rename, say) reached neither of the other
    two, and both of those hold customer files.

    A context manager rather than a ``write(data)`` function because one
    caller does not have the bytes: the upload route spills a request stream
    into the temporary path chunk by chunk, and a bytes-shaped API would have
    forced it to buffer the whole file first — which is the thing it exists
    not to do.

    Deliberately NOT ``src/parquet_publish.py::atomic_publish``: that one
    ``chmod``s to 0644, which is wrong for a file one reporter uploaded, and
    names its temporary per PROCESS — the wrong collision domain for two
    uploads running in one worker.
    """
    directory.mkdir(parents=True, exist_ok=True)
    tmp = _part_path(directory, name)
    try:
        yield tmp
        os.replace(tmp, directory / name)
    except BaseException:
        tmp.unlink(missing_ok=True)  # never leave a .part behind on failure
        raise


def _part_path(directory: Path, name: str) -> Path:
    return directory / f".{name}.{uuid4().hex}.part"


@asynccontextmanager
async def publishing_off_loop(directory: Path, name: str) -> AsyncIterator[Path]:
    import anyio

    await run_in_threadpool(lambda: directory.mkdir(parents=True, exist_ok=True))
    tmp = _part_path(directory, name)
    try:
        yield tmp
        await run_in_threadpool(os.replace, tmp, directory / name)
    except BaseException:
        with anyio.CancelScope(shield=True):
            await run_in_threadpool(lambda: tmp.unlink(missing_ok=True))
        raise


def publish_bytes(directory: Path, name: str, data: bytes) -> None:
    """:func:`publishing` for a caller that already holds the whole file."""
    with publishing(directory, name) as tmp:
        tmp.write_bytes(data)


def _declared_media_type(raw: str | None) -> str:
    """The browser's word about a file's type, reduced to something storable.

    Never trusted beyond the allowlist tests it later feeds: the serve route
    compares it against ``_INLINE_MEDIA_TYPES`` to decide inline versus
    download, and step 3 will compare it against the same set to decide a
    media node versus a link. Both are allowlist decisions, so a value
    outside this shape can safely become the generic type instead of
    refusing the upload — the reporter keeps a file they can download, and a
    label nobody can parse was never going to be the reason they uploaded it.

    Parameters (``; charset=…``) are dropped rather than stored: the two
    readers only ever compare the bare type, and keeping the tail would mean
    every comparison has to strip it again.
    """
    token = (raw or "").split(";", 1)[0].strip().lower()
    return token if _MEDIA_TYPE_RE.match(token) else "application/octet-stream"


#: What a normalized name falls back to when nothing printable is left. The
#: route never reaches it (a blank name is refused before this runs); a row
#: written before normalization existed might.
_FALLBACK_UPLOAD_FILENAME = "attachment"


def normalize_upload_filename(raw: str | None) -> str:
    """The one rule for what a reporter's file is called, everywhere.

    Applied by the upload route before the row is written, so what is stored,
    what the thread strip shows, what the download is named and what the
    support tracker receives are one string. The sender applies it again,
    which changes nothing on a normalized name and repairs a row step 2's
    route wrote before this rule existed.

    **Replaces, never refuses.** A refusal here costs the reporter their file
    over a character they may not have typed. Each rule below is aimed at
    something the tracker's receiver refuses permanently (``invalid_payload``,
    which leaves the file stranded behind ``external_error``) or builds a
    header from:

    * ``/`` and ``\\`` become ``_`` — the receiver refuses a path separator.
    * Every control character (Unicode ``Cc``: NUL, tab, CR, LF, DEL, …)
      becomes ``_`` — the receiver puts the name in a multipart header and
      strips only CR and LF itself, so anything else is a header the tracker
      may reject.
    * Surrounding whitespace is trimmed, and a name with nothing left becomes
      ``attachment`` — the receiver refuses a blank one.

    **Length is not this function's rule**: the route refuses a name over 255
    characters before storing it, far inside the receiver's 1,000, so no row
    can carry one.
    """
    name = "".join("_" if ch in "/\\" or unicodedata.category(ch) == "Cc" else ch for ch in str(raw or "")).strip()
    return name or _FALLBACK_UPLOAD_FILENAME


def upload_dir(issue_id: str) -> Path:
    """Where one report's REPORTER-uploaded comment files live.

    A sibling of :func:`attachment_dir`, never the same directory, and the
    separation is the point rather than tidiness. Inbound names its files by
    the TRACKER's id; these are named by an id minted here. Sharing one
    directory would let a locally minted id collide with a tracker id and
    serve the wrong file under the right authorization — the two would
    authorize identically and disagree about which bytes they meant.
    """
    return _screenshot_dir(issue_id) / "uploads"


def upload_rel_path(issue_id: str, upload_id: str) -> str:
    """What goes in ``issue_comment_uploads.stored_path``. Beside the
    directory it describes, so the string and the path cannot drift."""
    return f"issues/{issue_id}/uploads/{upload_id}"


def _screenshot_dir(issue_id: str) -> Path:
    base = (Path(get_data_dir()) / "issues").resolve()
    target = (base / issue_id).resolve()
    if not target.is_relative_to(base):
        raise _err(400, "issue_not_found", "invalid issue id")
    return target


def _content_disposition(raw: Any, *, inline: bool) -> str:
    """A ``Content-Disposition`` for a name chosen outside this instance.

    Two existing conventions are reused rather than a third invented.
    ``sanitize_filename`` (``app/chat/artifact_harvest.py``) is this repo's
    answer to a filename from an untrusted author: it strips CR/LF and quotes
    before taking the basename, which is what stops header injection and
    quote-breakout. Then the two disposition shapes come from
    ``app/api/attachments.py``, which already solves exactly this — plain
    ``filename="…"`` when the name survives percent-quoting unchanged, RFC
    5987 ``filename*`` otherwise, both of which every client parses.

    So a screenshot named in Czech downloads under its own name instead of a
    row of underscores, and nothing here needed a new rule.
    """
    from app.chat.artifact_harvest import sanitize_filename

    name = sanitize_filename(str(raw or ""))
    quoted = quote(name)
    if quoted == name:
        return f'{"inline" if inline else "attachment"}; filename="{name}"'
    return f"{'inline' if inline else 'attachment'}; filename*=utf-8''{quoted}"


def _envelope(rows: list[dict], count: Callable[[], int], limit: int, offset: int = 0) -> dict[str, Any]:
    total = count() if len(rows) >= limit else 0
    truncated = {"limit": limit, "total": total} if total > offset + len(rows) else None
    return {"data": rows, "count": len(rows), "truncated": truncated}


_MAX_OFFSET = 1_000_000


def _clamp(limit: int) -> int:
    return min(limit, 500)


_MAX_FILTER_VALUES = 50
_STAFF_FACETS = ("status", "team", "reporter", "parked", "created")
_MAX_FILTER_VALUE_CHARS = 300
_WAITING_TEAM_LABEL = "Waiting for triage"
_NO_TEAM_LABEL = "No team"
_NO_CATEGORY_LABEL = "No category"


@dataclass(frozen=True)
class QueueQuery:
    team: tuple[str, ...]
    category: tuple[str, ...]
    reporter: tuple[str, ...]
    parked: bool
    created: str | None
    order: str
    facets: bool


def queue_query(
    team: list[str] = Query(default=[]),
    category: list[str] = Query(default=[]),
    reporter: list[str] = Query(default=[]),
    parked: bool = False,
    created: Literal["7d", "30d", "90d", "365d"] | None = None,
    order: Literal["activity", "created"] = "activity",
    facets: bool = False,
) -> QueueQuery:
    for name, values in (("team", team), ("category", category), ("reporter", reporter)):
        if len(values) > _MAX_FILTER_VALUES or any(len(v) > _MAX_FILTER_VALUE_CHARS for v in values):
            raise _err(
                400,
                "invalid_filter",
                f"{name} takes at most {_MAX_FILTER_VALUES} values of at most {_MAX_FILTER_VALUE_CHARS} characters",
            )
    return QueueQuery(
        team=tuple(team),
        category=tuple(category),
        reporter=tuple(reporter),
        parked=parked,
        created=created,
        order=order,
        facets=facets,
    )


def _queue_filters(query: QueueQuery, rubric: Any, *, staff: bool = True) -> QueueFilters:
    teams = (
        QueueTeams(live=tuple(r.id for r in live_targets(rubric)), default=DEFAULT_RESPONDER_ID)
        if rubric is not None and staff
        else None
    )
    return QueueFilters(
        teams=query.team if teams is not None else (),
        categories=query.category,
        reporters=query.reporter,
        parked=query.parked,
        created=query.created,
        order=query.order,
        team_map=teams,
    )


def _wanted(query: QueueQuery, offset: int, *names: str, categorizes: bool | None) -> tuple[str, ...]:
    if not query.facets or offset > 0:
        return ()
    return (*names, *(("category",) if categorizes else ()))


def _team_name(rubric: Any, team: str) -> str | None:
    if rubric is None:
        return None
    responder = resolve_responder(rubric, team)
    return responder.name if responder.id == team else None


def _labelled(facets: dict[str, list[dict]], rubric: Any, *, names: bool) -> dict[str, list[dict]]:
    from app.services.issue_responders import accounts, usable_name

    for item in facets.get("team", []):
        item["label"] = (
            _WAITING_TEAM_LABEL
            if item["value"] == WAITING_TEAM
            else _NO_TEAM_LABEL
            if item["value"] == NO_TEAM
            else _team_name(rubric, item["value"])
        )
    for item in facets.get("category", []):
        if item["value"] == NO_CATEGORY:
            item["label"] = _NO_CATEGORY_LABEL
    reporters = facets.get("reporter", [])
    known = accounts(item["value"] for item in reporters if item["count"] > 0) if names else {}
    for item in reporters:
        account = known.get(item["value"])
        email = item.pop("email", None)
        item["label"] = (usable_name(account.get("name")) if account else None) or email
    return facets


def _queue_page(
    query: QueueQuery,
    offset: int,
    rows: Callable[[], list[dict]],
    count: Callable[[], int],
    facets: Callable[[], dict[str, list[dict]]],
    lim: int,
) -> dict[str, Any]:
    envelope = _envelope(rows(), count, lim, offset)
    if query.facets and offset == 0:
        envelope["facets"] = facets()
    return envelope


def _status_or_400(status: list[str]) -> str | tuple[str, ...] | None:
    tokens = {token for token in status if token}
    if not tokens <= {*ISSUE_STATUSES, ISSUE_STATUS_ACTIVE, "all"}:
        accepted = ", ".join((*ISSUE_STATUSES, ISSUE_STATUS_ACTIVE))
        raise _err(400, "invalid_status", f"status must be one of {accepted} or all")
    if not tokens or "all" in tokens:
        return None
    if len(tokens) == 1:
        return next(iter(tokens))
    stored = {s for token in tokens for s in (_ACTIVE_STATUSES if token == ISSUE_STATUS_ACTIVE else (token,))}
    if stored >= set(ISSUE_STATUSES):
        return None
    return tuple(s for s in ISSUE_STATUSES if s in stored)


_ACTIVE_STATUSES = tuple(s for s in ISSUE_STATUSES if s != "resolved")


@router.post("/api/issues", status_code=201)
async def create_issue(
    body: IssueCreate,
    request: Request,
    background: BackgroundTasks,
    user: dict = Depends(get_current_user),
    repo: Any = Depends(_issues_repo),
):
    """Report a problem (any signed-in caller). Stored in the instance; a text
    summary is mirrored to ``issues.webhook_url`` in the background."""
    reporter_id, reporter_email = _reporter(user)
    title = _clean(body.title)
    if not title:
        raise _err(400, "missing_title", "title is required")
    # Before the context walk: a refused page_url should not first pay for
    # capping and re-encoding up to 32 KB of context it is about to discard.
    page_url = _page_url(body.page_url)
    context = {**(_cap_context(body.context) or {}), **{k: v for k, v in _server_context(request).items() if v}}
    screenshot = await _chat_screenshot(request, user, body.screenshot_file) if body.screenshot_file else None
    base_url = await run_in_threadpool(_public_base_url, request)
    row = file_report(
        repo,
        background,
        base_url=base_url,
        expect_screenshot=bool(body.expect_screenshot),
        title=title,
        body=_clean(body.body),
        kind=body.kind,
        created_by=reporter_id,
        created_by_email=reporter_email,
        source_surface=_surface(request),
        page_url=page_url,
        context=context,
    )

    from src.audit_helpers import log_safe

    log_safe(
        user_id=reporter_id,
        action="issue.report",
        resource=row["id"],
        params={"kind": row["kind"], "surface": row["source_surface"]},
    )
    if screenshot is not None:
        _attach_screenshot(repo, row["id"], screenshot)
        row = repo.get(row["id"]) or row
        log_safe(
            user_id=reporter_id,
            action="issue.screenshot",
            resource=row["id"],
            params={"bytes": len(screenshot), "source": "chat_file"},
        )
    return row


def file_report(
    repo: Any,
    background: BackgroundTasks,
    *,
    base_url: str,
    expect_screenshot: bool = False,
    in_transaction: Any = None,
    **fields: Any,
) -> dict:
    row = repo.create(**fields, screenshot_expected=expect_screenshot, in_transaction=in_transaction)

    async def _mirror() -> None:
        """Post the operator summary once, from the report's CURRENT state.

        Deliberately re-reads instead of mirroring the ``row`` captured above:
        a screenshot arrives on a SEPARATE request (``PUT .../screenshot``)
        that the client cannot even start until this 201 has been received, so
        the creation snapshot never has ``screenshot_path`` set and the
        message promised a link it never carried (#2402).

        When the client says a screenshot is coming, wait for it — bounded, so
        a capture that fails or never uploads costs the operator a short delay
        and not the notification itself. Exactly one message is sent either
        way; the wait is what decides whether it can name the screenshot.

        ``async def`` on purpose, and the single most important thing about
        this function. Starlette runs a SYNCHRONOUS background callback in
        the same bounded anyio worker pool that serves synchronous
        dependencies — ``get_current_user`` among them — so a blocking
        ``time.sleep`` here would park a request thread for the whole wait.
        The web dialog ticks the screenshot box by default, so enough
        simultaneous reports would exhaust the pool and stall authentication
        for every other request, including the very screenshot upload each
        wait is waiting for: a self-inflicted deadlock under load (Devin
        review on #2402). Sleeping on the event loop costs no thread, and the
        blocking repository and webhook calls are offloaded individually.
        """
        import anyio

        from app.services.issue_notifier import notify_issue_filed
        from app.services.support_sender import deliver_report

        loop_deadline = anyio.current_time() + _SCREENSHOT_WAIT_SEC if expect_screenshot else 0.0
        current = row
        while True:
            fresh = await anyio.to_thread.run_sync(lambda: repo.get(row["id"]))
            if fresh is None:  # deleted under us — nothing to mirror
                return
            current = fresh
            if current.get("screenshot_path") or anyio.current_time() >= loop_deadline:
                break
            await anyio.sleep(_SCREENSHOT_POLL_SEC)
        # Did the wait give up on a screenshot that is still coming?
        screenshot_pending = bool(expect_screenshot) and not current.get("screenshot_path")

        # Bounded so the SUPPORT send below still happens. `notify_issue_filed`
        # swallows its own failures, but `mark_webhook_delivered` is a database
        # write, and a blip there would abort this whole task — leaving the
        # report unmirrored on a branch where this is the only immediate
        # trigger. The two are independent consumers of one report and the
        # comment below says so; this is what makes it true in BOTH
        # directions, not just the one the test covers.
        try:
            posted = await anyio.to_thread.run_sync(lambda: notify_issue_filed(current, public_base_url=base_url))
            if posted:
                await anyio.to_thread.run_sync(lambda: repo.mark_webhook_delivered(current["id"]))
        except Exception:
            logger.exception("operator mirror failed for issue %s; continuing to the support mirror", current["id"])

        # The support mirror rides the SAME wait, after the operator webhook.
        #
        # After, because these are two independent consumers and the webhook
        # is the one an operator watches; a slow tracker must not delay it.
        # The same wait, because the screenshot arrives on a SEPARATE request
        # the client cannot start until this 201 is in its hands, and the
        # outbound contract carries an attachment only on the file operation
        # — there is no "attach it later". Sending before the upload lands
        # means that report's screenshot never reaches support at all. A
        # second independent wait would either race this one or double the
        # delay, so there is one.
        #
        # `deliver_report` carries its own boundary and re-checks every
        # precondition (configured, cutover, not already filed), so this
        # cannot fail the request and does not need a condition here.
        # **Filing is SKIPPED when the wait timed out on a screenshot that is
        # still coming**, and left to the retry worker instead.
        #
        # The wait is bounded (20 s) so a capture that fails never blocks the
        # operator webhook. But filing on expiry is not the safe default it
        # looks like: the attachment rides the file operation and there is no
        # "attach it later", and filing records `external_key`, which takes
        # the row out of the send queue for good. So a reporter on a slow
        # link uploading a 3 MiB PNG that lands at t+25 s would get a support
        # ticket with no screenshot and no way to ever add one — the exact
        # loss this ordering exists to prevent, just past the deadline.
        if screenshot_pending:
            logger.info(
                "issue %s: screenshot still pending after %.0fs — leaving the support send to the retry worker "
                "so the attachment is not lost",
                current["id"],
                _SCREENSHOT_WAIT_SEC,
            )
            return

        await anyio.to_thread.run_sync(lambda: deliver_report(current["id"]))

    background.add_task(_mirror)
    return row


@router.put("/api/issues/{issue_id}/screenshot", status_code=204)
async def put_screenshot(
    issue_id: str,
    request: Request,
    user: dict = Depends(get_current_user),
    repo: Any = Depends(_issues_repo),
):
    """Attach a PNG screenshot to a report — owner only, never an admin on
    someone else's behalf: the screenshot is what the REPORTER saw."""
    row = _owned_or_admin(repo, issue_id, user)
    if row["created_by"] != _reporter(user)[0]:
        raise _err(404, "issue_not_found", "only the reporter can attach the screenshot")
    # **Streamed, for the same reason the comment upload is.** This route read
    # the whole body into memory before it could check a single byte against
    # the cap — so the refusal cost exactly as much as an accepted capture, per
    # concurrent request, and the cap bounded what was STORED rather than what
    # was held. The counter is the check, which is also the honest one: a
    # `Content-Length` guard is skipped entirely by a chunked body.
    #
    # The magic-byte test still runs on the first bytes that arrive, so a
    # non-PNG is refused after one chunk instead of after a whole file.
    size = 0
    header = b""
    with publishing(_screenshot_dir(row["id"]), "screenshot.png") as tmp:
        with tmp.open("wb") as fh:
            async for chunk in request.stream():
                if len(header) < len(_PNG_MAGIC):
                    header += chunk[: len(_PNG_MAGIC) - len(header)]
                    if len(header) >= len(_PNG_MAGIC) and not header.startswith(_PNG_MAGIC):
                        raise _err(400, "screenshot_not_png", "screenshot must be a PNG")
                size += len(chunk)
                if size > _MAX_SCREENSHOT_BYTES:
                    raise _err(413, "screenshot_too_large", "screenshot must be under 3 MiB")
                fh.write(chunk)
        # A body shorter than the magic number never tripped the test above,
        # and an empty one is not a PNG either.
        if not header.startswith(_PNG_MAGIC):
            raise _err(400, "screenshot_not_png", "screenshot must be a PNG")
    repo.set_screenshot(row["id"], f"issues/{row['id']}/screenshot.png")

    from src.audit_helpers import log_safe

    log_safe(user_id=_reporter(user)[0], action="issue.screenshot", resource=row["id"], params={"bytes": size})
    return Response(status_code=204)


@router.get("/api/issues/{issue_id}/screenshot")
async def get_screenshot(
    issue_id: str,
    user: dict = Depends(get_current_user),
    repo: Any = Depends(_issues_repo),
):
    """Stream the attached screenshot back — the reporter, a responder of the report, or any admin."""
    row = _owned_or_admin(repo, issue_id, user)
    if not row.get("screenshot_path"):
        raise _err(404, "issue_not_found", "no screenshot on this issue")
    path = _screenshot_dir(row["id"]) / "screenshot.png"
    if not path.is_file():
        raise _err(404, "issue_not_found", "screenshot file is missing")
    return FileResponse(
        path,
        media_type="image/png",
        headers={
            "Content-Disposition": 'inline; filename="screenshot.png"',
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "SAMEORIGIN",
            "Cache-Control": "private, no-store",
            "Content-Security-Policy": "frame-ancestors 'self'; object-src 'none'; base-uri 'none'",
        },
    )


@router.get("/api/issues/{issue_id}/attachments/{attachment_id}")
async def get_comment_attachment(
    issue_id: str,
    attachment_id: str,
    user: dict = Depends(get_current_user),
    repo: Any = Depends(_issues_repo),
):
    """Stream a file that came with a comment synced from the support tracker.

    **The same ownership check the screenshot route applies**, and for the
    same reason: this is the reporter's own thread, and an admin reads it in
    the course of supporting them. ``_owned_or_admin`` runs first and the
    lookup is then scoped to that report, so naming another report's
    attachment id answers 404 rather than serving it.

    404 covers three states on purpose — no such file, bytes not fetched yet,
    and a file that could not be fetched at all. They are one answer to a
    reader (the picture is not here), and the page says which by rendering
    the filename in the image's place rather than by reading a status code.

    The headers mirror :func:`get_screenshot`'s. ``nosniff`` is the
    load-bearing one here rather than a copied habit: the media type is the
    tracker's string about a file somebody outside this instance uploaded, so
    a browser must not be free to decide it knows better. Anything that is
    not an image is sent as a download rather than opened on this origin.
    """
    row = _owned_or_admin(repo, issue_id, user)
    attachment = repo.get_attachment(row["id"], attachment_id)
    # Removed by support is the same answer: the bytes are already unlinked,
    # and the row alone must not be enough to reach a file that is not there.
    if not attachment or not attachment.get("stored_path") or attachment.get("removed_at"):
        raise _err(404, "issue_not_found", "no such attachment on this issue")

    # `stored_path` is a record of where the bytes went; the path is rebuilt
    # from the containment helper instead, because treating a database string
    # as a filesystem path is how a path check gets skipped.
    return _serve_stored_file(
        attachment_dir(row["id"]),
        str(attachment["external_attachment_id"]),
        filename=attachment["filename"],
        media_type=attachment["media_type"],
    )


def upload_filename(filename: str) -> str:
    name = _clean(filename)
    if not name:
        raise _err(400, "missing_filename", "filename is required")
    name = normalize_upload_filename(name)
    if len(name) > 255:
        raise _err(400, "filename_too_long", "filename must be under 256 characters")
    return name


def refuse_closed_thread(repo: Any, row: dict) -> None:
    original = repo.duplicate_of(row["id"])
    if original is not None:
        raise _marked_duplicate(int(original["number"]))
    if not _replies_open(row):
        raise _replies_closed()


def _upload_target(repo: Any, issue_id: str, comment_id: str, user: Any) -> dict:
    row = _owned_or_admin(repo, issue_id, user)
    refuse_closed_thread(repo, row)
    comment = repo.get_comment(comment_id)
    if not comment or str(comment["issue_id"]) != str(row["id"]) or not _is_comment_author(comment, user):
        raise _err(404, "comment_not_found", "No comment you can attach to.")
    return row


@router.post("/api/issues/{issue_id}/comments/{comment_id}/uploads", status_code=201)
async def post_comment_upload(
    issue_id: str,
    comment_id: str,
    request: Request,
    background: BackgroundTasks,
    filename: str,
    media_type: str | None = None,
    user: dict = Depends(get_current_user),
    repo: Any = Depends(_issues_repo),
):
    """Attach one file to a comment that already exists.

    **A raw-body POST with an explicit content type, NOT a
    ``multipart/form-data`` form post, and that is what stands in for a CSRF
    token.** A cross-origin HTML form can only produce a *simple* request:
    its ``Content-Type`` is one of ``application/x-www-form-urlencoded``,
    ``multipart/form-data`` or ``text/plain``, and it cannot send a raw
    binary body at all. Requiring ``application/octet-stream`` therefore puts
    this request outside what a form can forge — the browser preflights it,
    and a cross-origin preflight this app does not answer never reaches the
    handler. It is the same reason ``put_screenshot`` needs no token, written
    down here because it is the whole justification and none of it is visible
    in the code.

    The content type is FIXED rather than "the file's own type" for one
    concrete reason: ``text/plain`` IS form-encodable, so accepting the
    browser's declared type would hand a plain-text log upload the exact
    shape the paragraph above rules out. The file's real type travels as the
    ``media_type`` query parameter, where it is data rather than a transport
    instruction, and the filename travels the same way.

    **RBAC: whoever may comment on a report may attach to that comment** —
    ``_owned_or_admin``, the same gate ``add_comment`` applies, and NOT
    ``put_screenshot``'s owner-only rule. That rule does not generalise: a
    screenshot of the page the reporter saw is a claim about their session
    and an admin cannot make it on their behalf, while a file chosen from a
    picker carries no such claim. The admin comment gate widened on
    2026-09-22 (``_deliver_comment`` now refuses only ``support``), so an
    admin's words already travel under their own name; a file is not a
    different question from the words it accompanies.

    **The comment must be one the CALLER wrote**, which is narrower than the
    gate and follows from the same sentence: a comment's ``author_kind`` is
    what says whose its files are, so putting a file on somebody else's
    comment would attribute it to them. Nothing legitimate does it — a client
    uploads onto the comment it has just been handed a 201 for — and the
    answer is 404 rather than 403, like every other ownership refusal here.

    ``409 replies_closed`` when the support tracker closed replies without naming a ticket,
    the same refusal ``add_comment`` gives.
    """
    declared = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if declared != _UPLOAD_CONTENT_TYPE:
        raise _err(
            415,
            "unsupported_content_type",
            f"the upload body must be sent as {_UPLOAD_CONTENT_TYPE}",
            "the file's own type goes in the media_type query parameter",
        )
    name = upload_filename(filename)
    row = await run_in_threadpool(_upload_target, repo, issue_id, comment_id, user)
    author_id, _ = _reporter(user)
    return await store_comment_upload(repo, request, background, row, comment_id, name, media_type, user_id=author_id)


async def store_comment_upload(
    repo: Any,
    request: Request,
    background: BackgroundTasks,
    row: dict,
    comment_id: str,
    name: str,
    media_type: str | None,
    *,
    user_id: str | None,
    fenced: bool = False,
    **audit: Any,
) -> dict:
    import anyio

    # Minted here, never taken from the caller: it names the file on disk, and
    # it is written into a path below. A hex uuid is inside `ATTACHMENT_ID_RE`
    # by construction, which is what lets the serve route re-validate the
    # string a URL supplied and mean something by it.
    upload_id = uuid4().hex
    cap = _upload_cap()
    # **Streamed to disk, never buffered whole.** `await request.body()`
    # accumulates every chunk in a list and then joins them, so an upload at
    # the cap held about twice its own size in memory, per concurrent request,
    # before a single byte could be refused. Spilling into the `.part` file
    # with a running count caps resident bytes at one chunk — and makes the
    # count itself the only size check there is, which is the honest one: a
    # `Content-Length` guard is skipped entirely by a chunked body, so a
    # client that does not declare a length walked past it.
    size = 0
    directory = await run_in_threadpool(upload_dir, row["id"])
    async with publishing_off_loop(directory, upload_id) as tmp:
        async with await anyio.open_file(tmp, "wb") as fh:
            async for chunk in request.stream():
                size += len(chunk)
                if size > cap:
                    # Raised INSIDE the context manager, so the partial file
                    # is unlinked on the way out and a refused upload leaves
                    # nothing behind.
                    raise _err(413, "upload_too_large", _too_large_message(cap))
                await fh.write(chunk)
        if not size:
            raise _err(400, "empty_upload", "the upload body is empty")

    upload = await _record_upload(
        repo,
        fenced,
        lambda: (directory / upload_id).unlink(missing_ok=True),
        upload_id=upload_id,
        comment_id=comment_id,
        issue_id=row["id"],
        filename=name,
        media_type=_declared_media_type(media_type),
        size_bytes=size,
        stored_path=upload_rel_path(row["id"], upload_id),
        max_uploads=_MAX_UPLOADS_PER_COMMENT,
    )
    if upload is None:
        # The cap, decided under the comment's own row lock rather than by a
        # count this route took a moment earlier: two concurrent uploads both
        # read four and both inserted a fifth and sixth. The bytes are already
        # on disk, so they come back off.
        await run_in_threadpool(lambda: (directory / upload_id).unlink(missing_ok=True))
        raise _too_many_uploads()

    from src.audit_helpers import log_safe

    await run_in_threadpool(
        log_safe,
        user_id=user_id,
        action="issue.comment_upload",
        resource=row["id"],
        params={"comment_id": comment_id, "bytes": size, **audit},
    )

    # **An upload is what sends its comment.** The comment's own 201 scheduled
    # a send that deferred — its files were still coming — so without this a
    # reply carrying a picture would wait a whole worker interval to reach
    # support. Scheduled for every upload: whether the set is complete is
    # `_uploads_still_coming`'s question, and every upload but the last is
    # answered "not yet" by it at the cost of one count. By id, so the send
    # reads the comment as it is now rather than as this route found it.
    from app.services.support_sender import deliver_comment_after_upload

    background.add_task(deliver_comment_after_upload, comment_id)
    # The caller's own file, and not sent yet: what `get_issue` would say about
    # it, so the chip the page paints from this answer offers the same delete.
    return {**upload, "sent": False, "removed": False, "deletable": True}


#: The refusal for a file that is, or may already be, on the tracker.
_ALREADY_SENT = (
    409,
    "already_sent",
    "this file has been sent to support, or may have been, so deleting it here would not remove their copy",
    "ask support to remove it from the ticket; it then disappears here too",
)

_ALREADY_LINKED = (
    409,
    "already_sent",
    "this file has been sent to support as a download link, so deleting it here would not remove a copy they saved",
    "ask support to delete any copy they saved",
)


@router.delete("/api/issues/{issue_id}/uploads/{upload_id}", status_code=204)
async def delete_comment_upload(
    issue_id: str,
    upload_id: str,
    background: BackgroundTasks,
    user: dict = Depends(get_current_user),
    repo: Any = Depends(_issues_repo),
):
    """Delete a file the caller attached, while it has not left this instance.

    **Only while no send has been attempted.** Not merely "the tracker holds
    no id": a send that timed out leaves the id NULL, and the tracker may
    have stored the file anyway. Once one may have crossed, deleting the
    local copy would remove nothing support can see and leave the reporter
    believing it gone; the answer is ``409 already_sent`` with a hint to ask
    support, who can remove it in the tracker — which then reaches this
    instance as a tombstone (``removed_attachments`` on the push).

    **CSRF**: ``DELETE`` is outside what a cross-origin HTML form can send, so
    a forged request must come from ``fetch``, which the browser preflights
    and this app does not answer cross-origin — the reasoning
    :func:`post_comment_upload` gives for its fixed content type, reached here
    by the method alone. ``CsrfOriginMiddleware`` refuses a cookie-borne
    cross-site one as well.

    **Whose file**: the comment's author only, the rule the upload route
    applies, and narrower than ``_owned_or_admin``. An admin reads the thread
    and may not take a reporter's file off it. Every refusal about WHICH file
    is a 404, like every other ownership refusal here.

    **Never under a send.** The file's claim (``claim_upload_send``) is what
    the sender holds while its bytes are on the wire, and the guarded UPDATE
    refuses while it is held: ``409 upload_in_flight``, because a delete that
    won would tell the reporter a file was gone that support is about to
    receive. Once a send has been attempted at all (``send_attempted_at``,
    stamped before the request) the answer is ``already_sent``, even if that
    send crashed with no answer recorded. That UPDATE decides, not the reads
    above it. A failed unlink answers ``503 delete_failed`` with the row
    already removed, and repeating the delete finishes it.
    """
    row = _owned_or_admin(repo, issue_id, user)
    author_id, _ = _reporter(user)
    upload = repo.get_upload(row["id"], upload_id) if ATTACHMENT_ID_RE.match(upload_id) else None
    if not upload or not _is_comment_author(repo.get_comment(str(upload["comment_id"])), user):
        raise _err(404, "issue_not_found", "no such upload on this issue")
    if upload.get("removed_at") and (
        # Already deleted. Repeating the delete of one's OWN upload (no
        # tracker id: support's removal always has one) finishes an unlink
        # that failed the first time; with the bytes gone it is not found.
        upload.get("external_attachment_id") or not (upload_dir(row["id"]) / upload_id).exists()
    ):
        raise _err(404, "issue_not_found", "no such upload on this issue")
    try:
        if upload.get("removed_at"):
            # A retry: the row is already removed, so only the unlink is left,
            # and the rest of a successful delete (audit, re-send) follows.
            repo.finish_local_removal(row["id"], upload_id)
            removed = True
        else:
            removed = repo.remove_local_upload(row["id"], upload_id)
    except OSError:
        # The row is removed (nothing serves or sends it); only the bytes are
        # left, and the same delete again is the retry.
        logger.warning("upload %s on %s could not be unlinked", upload_id, row["id"], exc_info=True)
        raise _err(503, "delete_failed", "the file could not be deleted right now", "try again in a moment") from None
    if not removed:
        # The guarded UPDATE decided; this read only says why.
        fresh = repo.get_upload(row["id"], upload_id)
        if not fresh or fresh.get("removed_at"):
            raise _err(404, "issue_not_found", "no such upload on this issue")
        if fresh.get("sending") and not fresh.get("external_attachment_id"):
            raise _err(
                409,
                "upload_in_flight",
                "this file is being sent to support right now",
                "try again in a moment; if it has gone, ask support to remove it",
            )
        # Sent, or a send was attempted: either may have put the file on the
        # tracker.
        raise _err(*(_ALREADY_LINKED if fresh.get("link_sent_at") else _ALREADY_SENT))

    from src.audit_helpers import log_safe

    log_safe(
        user_id=author_id,
        action="issue.comment_upload_delete",
        resource=row["id"],
        params={"comment_id": str(upload["comment_id"]), "upload_id": upload_id},
    )
    # The comment may have been waiting on this very file (backing off, and
    # still entitled to hold); nothing holds it now, so try it again rather
    # than leave the words to the next worker tick.
    from app.services.support_sender import deliver_comment_after_upload

    background.add_task(deliver_comment_after_upload, str(upload["comment_id"]))
    return Response(status_code=204)


@router.get("/api/issues/{issue_id}/uploads/{upload_id}")
async def get_comment_upload(
    issue_id: str,
    upload_id: str,
    user: dict = Depends(get_current_user),
    repo: Any = Depends(_issues_repo),
):
    """Stream a file the reporter attached to one of their own comments.

    **A separate route segment from inbound's ``/attachments/``, and it has
    to be.** The two read different tables, and an id minted here can equal a
    tracker's id — one route trying both would authorize a file with the
    other direction's rules and serve the wrong bytes to a caller who is
    genuinely allowed to see *a* file with that id. Staying off
    ``/attachments/`` also keeps these files outside ``MINTED_ATTACHMENT_RE``,
    which is correct: a reporter's own upload is never referenced from a
    markdown body.

    Everything below the authorization is :func:`_serve_stored_file`, the
    same function :func:`get_comment_attachment` calls — the id
    re-validation, the containment, the inline allowlist and the headers are
    one security contract and they get one copy. What is left here is the
    part that genuinely differs: which table the row comes from, and that the
    file on disk is named by its own primary key rather than by a tracker's
    id. The media type it carries was chosen by the person who picked the
    file rather than by a tracker — a different author, the same trust level.
    """
    row = _owned_or_admin(repo, issue_id, user)
    upload = repo.get_upload(row["id"], upload_id)
    if not upload or not upload.get("stored_path") or upload.get("removed_at"):
        raise _err(404, "issue_not_found", "no such upload on this issue")
    # Named on disk by its own primary key, which is the one difference from
    # the inbound route above — that one is named by the TRACKER's id.
    return _serve_stored_file(
        upload_dir(row["id"]),
        str(upload["id"]),
        filename=upload["filename"],
        media_type=upload["media_type"],
    )


_LINK_NOT_FOUND = (404, "issue_not_found", "no such file")


@router.get(
    LINK_PATH_PREFIX + "/{issue_id}/{upload_id}/{expires}/{signature}",
    response_class=DisconnectAwareFileResponse,
    responses={200: {"content": {"application/octet-stream": {}}}},
)
def download_linked_upload(issue_id: str, upload_id: str, expires: str, signature: str) -> FileResponse:
    """Download a reporter's file through the signed link its comment carried to support.

    **No login, on purpose.** A file over the support transport's attachment
    cap (3.5 MB) cannot cross as an attachment, so the copy of the comment
    sent to the support tracker carries a link to it instead, and the person
    who follows that link works in the tracker with no account on this
    instance. A file mirrored into the tracker stays there indefinitely; a
    link that expires 30 days after the comment was sent is less exposure
    over time. The trade is that whoever holds a copied URL can download the
    file until it expires. These guards bound that:

    * the path carries an HMAC-SHA256 signature over this report, this upload
      and the expiry, under a key derived only for these links from the
      server's signing secret, compared in constant time and checked BEFORE
      anything is read from the database;
    * a bad signature, an expired link, a deleted upload and a missing file
      all answer the same 404, so the route is no oracle for which ids exist;
    * the file is always a download: ``Content-Disposition: attachment``,
      ``application/octet-stream``, ``nosniff`` and a sandboxing CSP, so an
      uploaded HTML or SVG never renders in this instance's origin;
      ``Cache-Control: private, no-store``;
    * no session is read or written, and every download is audit-logged with
      the upload id (never the bytes).
    """
    from app.services.issue_file_links import verify

    if not ATTACHMENT_ID_RE.match(issue_id) or not ATTACHMENT_ID_RE.match(upload_id):
        raise _err(*_LINK_NOT_FOUND)
    if not verify(issue_id, upload_id, expires, signature):
        raise _err(*_LINK_NOT_FOUND)
    directory = upload_dir(issue_id)
    upload = _issues_repo().get_upload(issue_id, upload_id)
    if not upload or upload.get("removed_at") or not (directory / upload_id).is_file():
        raise _err(*_LINK_NOT_FOUND)

    from src.audit_helpers import log_safe

    log_safe(
        user_id=None,
        action="issue.file_link_download",
        resource=issue_id,
        params={"upload_id": upload_id, "comment_id": str(upload["comment_id"])},
    )
    return _serve_stored_file(
        directory, upload_id, filename=upload["filename"], media_type=upload["media_type"], download_only=True
    )


@router.get(
    SCREENSHOT_LINK_PATH_PREFIX + "/{issue_id}/{expires}/{signature}",
    response_class=DisconnectAwareFileResponse,
    responses={200: {"content": {"image/png": {}}}},
)
def view_linked_screenshot(issue_id: str, expires: str, signature: str) -> FileResponse:
    """Show a report's screenshot through the signed link its chat mirror carried.

    **No login, on purpose.** The operator mirror posts each report to a team
    chat channel, and the people reading it are not the report's owner and
    mostly not admins, so the login-gated screenshot route answers them with a
    wall. The link is what lets them see the picture with one click. The trade
    is that whoever holds a copied URL can see the screenshot until the link
    expires, 30 days after the report was mirrored. These guards bound that:

    * the path carries an HMAC-SHA256 signature over this report and the expiry,
      under a key derived only for these links from the server's signing
      secret (a different key from the support file links), compared in
      constant time and checked BEFORE anything is read from the database;
    * a bad signature, an expired link, a deleted report and a missing file all
      answer the same 404, so the route is no oracle for which ids exist;
    * only the stored PNG is ever served, as ``image/png`` with ``nosniff``, a
      sandboxing CSP and ``Cache-Control: private, no-store``;
    * no session is read or written, and every view is audit-logged.
    """
    from app.services.issue_file_links import verify_screenshot

    if not ATTACHMENT_ID_RE.match(issue_id) or not verify_screenshot(issue_id, expires, signature):
        raise _err(*_LINK_NOT_FOUND)
    row = _issues_repo().get(issue_id)
    if not row or row.get("id") != issue_id or not row.get("screenshot_path") or withheld_from_sinks(row):
        raise _err(*_LINK_NOT_FOUND)
    path = _screenshot_dir(issue_id) / "screenshot.png"
    if not path.is_file():
        raise _err(*_LINK_NOT_FOUND)

    from src.audit_helpers import log_safe

    log_safe(user_id=None, action="issue.screenshot_link_view", resource=issue_id)
    return DisconnectAwareFileResponse(
        path,
        media_type="image/png",
        headers={
            "Content-Disposition": 'inline; filename="screenshot.png"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


@router.get("/api/issues/mine", response_model=IssueQueueEnvelope)
async def list_my_issues(
    status: list[str] = Query(default=[]),
    limit: int = Query(default=50, ge=1),
    offset: int = Query(default=0, ge=0, le=_MAX_OFFSET),
    q: str | None = Query(default=None, max_length=200),
    user: dict = Depends(get_current_user),
    query: QueueQuery = Depends(queue_query),
    repo: Any = Depends(_issues_repo),
):
    """The caller's own reports, newest activity first, or newest first with `order=created`.

    `q` keeps the reports whose title or message holds every word, ignoring case and accents; `#N` also matches
    report N. It searches only the caller's own reports. The list filters (`category`, `reporter`, `parked`,
    `created`) and `facets=true` work as on `GET /api/admin/issues`; `team` is ignored here. The facets here are
    status, category and created.
    """
    st, lim = _status_or_400(status), _clamp(limit)
    reporter_id, _ = _reporter(user)
    from app.web.route_helpers import support_tracker_categorizes

    def page() -> dict[str, Any]:
        rubric = active_rubric()
        filters = _queue_filters(query, rubric, staff=False)
        categorizes = support_tracker_categorizes()
        wanted = _wanted(query, offset, "status", "created", categorizes=categorizes)
        envelope = _queue_page(
            query,
            offset,
            lambda: repo.list_for_user(reporter_id, status=st, limit=lim, q=q, offset=offset, filters=filters),
            lambda: repo.count_for_user(reporter_id, status=st, q=q, filters=filters),
            lambda: _labelled(
                repo.facets_for_user(reporter_id, wanted=wanted, status=st, q=q, filters=filters), rubric, names=False
            ),
            lim,
        )
        return {
            **envelope,
            "categorizes": categorizes,
            "responder_queue": rubric is not None and scope_for(user, rubric) is not None,
        }

    return await run_in_threadpool(page)


@router.get("/api/issues/shared", response_model=IssueSharedQueueEnvelope)
def list_shared_issues(
    status: list[str] = Query(default=[]),
    limit: int = Query(default=50, ge=1),
    offset: int = Query(default=0, ge=0, le=_MAX_OFFSET),
    q: str | None = Query(default=None, max_length=200),
    user: dict = Depends(get_current_user),
    query: QueueQuery = Depends(queue_query),
    repo: Any = Depends(_issues_repo),
):
    """The reports the caller takes part in as a participant, newest activity first.

    Someone else filed them and added the caller, or a responder or an admin did. Restricted reports are
    filtered by the caller's rights, as on the admin queue. `q` keeps the reports whose title, message or reporter
    email holds every word, ignoring case and accents; `#N` also matches report N. The list filters, `order` and
    `facets=true` work as on `GET /api/admin/issues`, except `team`, which is ignored here; the facets here are
    status, category, reporter (labelled by email) and created.
    """
    from app.web.route_helpers import support_tracker_categorizes

    st, lim = _status_or_400(status), _clamp(limit)
    reporter_id, _ = _reporter(user)
    withheld, pages = _withheld_surface(user), _withheld_pages(user)
    hidden = {"exclude_surface": withheld, "exclude_pages": pages}
    rubric = active_rubric()
    filters = _queue_filters(query, rubric, staff=False)
    categorizes = support_tracker_categorizes()
    wanted = _wanted(query, offset, "status", "reporter", "created", categorizes=categorizes)
    envelope = _queue_page(
        query,
        offset,
        lambda: repo.list_shared_with(reporter_id, status=st, limit=lim, q=q, offset=offset, filters=filters, **hidden),
        lambda: repo.count_shared_with(reporter_id, status=st, q=q, filters=filters, **hidden),
        lambda: _labelled(
            repo.facets_shared_with(reporter_id, wanted=wanted, status=st, q=q, filters=filters, **hidden),
            rubric,
            names=False,
        ),
        lim,
    )
    _with_reporter_names(envelope["data"], include_name=False)
    return {
        **envelope,
        "categorizes": categorizes,
        "responder_queue": rubric is not None and scope_for(user, rubric) is not None,
    }


@router.get("/api/issues/assigned", response_model=IssueStaffQueueEnvelope)
async def list_assigned_issues(
    status: list[str] = Query(default=[]),
    limit: int = Query(default=100, ge=1),
    offset: int = Query(default=0, ge=0, le=_MAX_OFFSET),
    q: str | None = Query(default=None, max_length=200),
    user: dict = Depends(get_current_user),
    query: QueueQuery = Depends(queue_query),
    repo: Any = Depends(_issues_repo),
):
    """The reports assigned to a responder group the caller is in, newest activity first.

    A group the rubric names as a responder, or the coordinators group behind the default responder (which also
    takes reports whose responder left the rubric). Needs issue triage and responder queues on and the rubric on
    (`404 not_found` otherwise); `403 not_a_responder` when the caller is in no responder group. Restricted reports
    are filtered by the caller's rights, as on the admin queue. `q` keeps the reports whose title, message or
    reporter holds every word, ignoring case and accents; `#N` also matches report N. The list filters, `order`
    and `facets=true` work as on `GET /api/admin/issues`.
    """
    rubric = active_rubric()
    if rubric is None:
        raise _queues_off()
    scope = scope_for(user, rubric)
    if scope is None:
        raise _err(403, "not_a_responder", "You are in no group that responds to issue reports.")
    from app.web.route_helpers import support_tracker_categorizes

    st, lim = _status_or_400(status), _clamp(limit)
    hidden = withheld_filters(user)

    def page() -> dict[str, Any]:
        filters = _queue_filters(query, rubric)
        categorizes = support_tracker_categorizes()
        wanted = _wanted(query, offset, *_STAFF_FACETS, categorizes=categorizes)
        envelope = _queue_page(
            query,
            offset,
            lambda: repo.list_for_responders(
                scope, status=st, limit=lim, q=q, offset=offset, filters=filters, **hidden
            ),
            lambda: repo.count_for_responders(scope, status=st, q=q, filters=filters, **hidden),
            lambda: _labelled(
                repo.facets_for_responders(scope, wanted=wanted, status=st, q=q, filters=filters, **hidden),
                rubric,
                names=True,
            ),
            lim,
        )
        return {**_staff_envelope(envelope), "categorizes": categorizes, "responder_queue": True}

    return await run_in_threadpool(page)


@router.get("/api/issues/{issue_id}", response_model=IssueDetail)
async def get_issue(
    issue_id: str,
    user: dict = Depends(get_current_user),
    repo: Any = Depends(_issues_repo),
):
    """One report and its comment thread — the reporter's own, one assigned to a responder group the caller is in, one the caller takes part in, or any as admin.

    Each upload carries ``deletable``: whether THIS caller may delete it
    (:func:`delete_comment_upload`'s rule — their own comment, not sent, not
    removed). Decided here rather than in the page, which does not know who
    is looking; the route still decides again on the request itself.
    """
    row = _owned_or_admin(repo, issue_id, user)
    comments = repo.list_comments(row["id"])
    await run_in_threadpool(_fill_author_names, comments)
    for comment in comments:
        own = _is_comment_author(comment, user)
        for upload in comment["uploads"]:
            # A removed upload that is still listed was sent (support removed
            # it), so `sent` alone decides.
            upload["deletable"] = own and not upload["sent"]
    from app.services.issue_responders import staff_view

    admin = _is_admin(user)
    triage = await run_in_threadpool(staff_view, row, user, is_admin=admin)
    staff = admin or triage is not None
    participants, history = _participants_view(repo, row, user, staff=staff)
    duplicate_of = repo.duplicate_of(row["id"])
    if duplicate_of is not None and not _sees(repo, duplicate_of["id"], user):
        duplicate_of = {"id": None, "number": duplicate_of["number"], "can_open": False}
    via, external_reporter, comment_via = _connector_view(row, [comment["id"] for comment in comments], staff=staff)
    for comment in comments:
        if comment["id"] in comment_via:
            comment["via"] = {"name": comment_via[comment["id"]]}
    await run_in_threadpool(_with_reporter_names, [row], include_name=staff)
    return {
        **row,
        "comments": comments,
        "max_upload_bytes": _upload_cap(),
        "replies_open": _replies_open(row) and duplicate_of is None,
        "triage": triage,
        "participants": participants,
        "participant_history": history,
        "duplicate_of": duplicate_of,
        "awaiting_reporter": _awaiting_action(repo, row) if staff else None,
        "session_analysis_conversations": _session_analysis_conversations(row, user),
        "answer_hold": _answer_hold_view(repo, row, user, staff=staff),
        "via": via,
        "external_reporter": external_reporter,
        "responder": triage["responder"] if triage else None,
    }


def _fill_author_names(comments: list[dict]) -> None:
    from app.services.issue_responders import accounts

    attributed = [
        comment
        for comment in comments
        if comment.get("author_id")
        and not comment["author_id"].startswith("system:")
        and not comment.get("automated")
        and comment["author_kind"] != "support"
    ]
    known = accounts(comment["author_id"] for comment in attributed)
    for comment in attributed:
        author = known.get(comment["author_id"])
        comment["author_deleted"] = author is None
        if author is not None and not comment.get("author_display_name"):
            name = (author.get("name") or "").strip()
            if name:
                comment["author_display_name"] = name


def _connector_view(
    row: dict, comment_ids: list[str], *, staff: bool
) -> tuple[dict | None, dict | None, dict[str, str]]:
    from src.repositories import issue_connectors_repo

    found = issue_connectors_repo().via(row["id"], comment_ids)
    via, external = _via_fields(row, found["link"], staff=staff)
    return via, external, found["comments"]


def _via_fields(row: dict, link: dict | None, *, staff: bool) -> tuple[dict | None, dict | None]:
    if link is None:
        return None, None
    via = {"connector_id": link["connector_id"], "name": link["name"], "thread_url": link["thread_url"]}
    if staff and link["reporter_name"] and row["created_by"] == link["service_account_id"]:
        return via, {"name": link["reporter_name"]}
    return via, None


def _with_connector_names(envelope: dict[str, Any]) -> dict[str, Any]:
    from src.repositories import issue_connectors_repo

    links = issue_connectors_repo().via_many([row["id"] for row in envelope["data"]])
    for row in envelope["data"]:
        row["via"], row["external_reporter"] = _via_fields(row, links.get(row["id"]), staff=True)
    return envelope


def _staff_envelope(envelope: dict[str, Any]) -> dict[str, Any]:
    _with_reporter_names(envelope["data"])
    return _with_responders(_with_connector_names(envelope))


def _with_reporter_names(rows: list[dict[str, Any]], *, include_name: bool = True) -> None:
    from app.services.issue_responders import accounts, usable_name

    reported = [row for row in rows if not row["created_by"].startswith("system:")]
    known = accounts(row["created_by"] for row in reported)
    for row in reported:
        reporter = known.get(row["created_by"])
        account_backed = row.get("source_surface") != ISSUE_CONNECTOR_SURFACE or bool(row.get("created_by_email"))
        row["created_by_deleted"] = account_backed and reporter is None
        if include_name and reporter is not None:
            row["created_by_name"] = usable_name(reporter.get("name"))


def _with_responders(envelope: dict[str, Any]) -> dict[str, Any]:
    from app.services.issue_responders import holding_responders

    held = holding_responders([row["id"] for row in envelope["data"]])
    for row in envelope["data"]:
        row["responder"] = held.get(row["id"])
    return envelope


def _session_analysis_conversations(row: dict, user: Any) -> list[dict] | None:
    if row.get("source_surface") != SESSION_ANALYSIS_SIGNALS_SURFACE or not _reads_session_analysis_issues(user):
        return None
    from sqlalchemy.exc import SQLAlchemyError

    from app.instance_config import SESSION_ANALYSIS_FAILURE_ISSUES_BOUNDS, clamped_int, get_value
    from src.repositories import RequiresPostgresBackend, session_failure_issues_repo
    from src.session_analysis.failure_issues import panel_conversations

    default, lo, hi = SESSION_ANALYSIS_FAILURE_ISSUES_BOUNDS["max_sessions_per_update"]
    raw = get_value("session_analysis", "failure_issues", "max_sessions_per_update", default=default)
    limit = clamped_int(raw, default=default, lo=lo, hi=hi)
    try:
        return panel_conversations(session_failure_issues_repo().conversations_for_issue(row["id"], limit))
    except RequiresPostgresBackend:
        return None
    except SQLAlchemyError:
        logger.warning("could not read the session-analysis conversations of issue %s", row["id"], exc_info=True)
        return None


def _tracker_bound_after() -> datetime | None:
    from app import support_config

    cutover = support_config.cutover_at()
    return cutover if cutover is not None and support_config.outbound_can_reach_tracker() else None


def _awaiting_action(repo: Any, row: dict) -> str | None:
    action = {"open": "mark", "awaiting_customer": "undo"}.get(row["status"])
    if action is None or repo.tracker_holds(row["id"], bound_after=_tracker_bound_after()):
        return None
    return action


def _asks_for_person(repo: Any, row: dict, user: Any) -> bool:
    caller = _reporter(user)[0]
    return row["created_by"] == caller or _participates(repo, row, caller)


def _answer_hold_view(repo: Any, row: dict, user: Any, *, staff: bool) -> dict[str, Any] | None:
    from src.repositories import issue_connectors_repo, issue_triage_repo

    hold = issue_triage_repo().answer_hold(row["id"])
    if hold is None:
        return None
    view: dict[str, Any] = {
        "state": hold["state"],
        "can_escalate": hold["state"] in ANSWER_HOLD_ACTIVE_STATES and _asks_for_person(repo, row, user),
    }
    if staff:
        connector = issue_connectors_repo().get(hold["connector_id"]) if hold["connector_id"] else None
        view |= {
            "connector": {"id": connector["id"], "name": connector["name"]} if connector else None,
            "answer_by": hold["answer_by"],
            "resolve_after": hold["resolve_after"],
            "outcome": hold["outcome"],
        }
    return view


class IssueEscalated(BaseModel):
    report: IssueQueueRow


def _escalate(repo: Any, issue_id: str, user: Any) -> dict:
    from src.repositories.issue_reports_pg import AnswerRefused

    row = repo.get(issue_id)
    if row is None or _is_withheld(row, user) or not _asks_for_person(repo, row, user):
        raise _err(404, "not_found", f"No issue {issue_id!r} you can ask a person about.")
    try:
        moved = repo.ask_for_person(row["id"], by_reporter=row["created_by"] == _reporter(user)[0])
    except KeyError:
        raise _err(404, "not_found", f"No issue {issue_id!r} you can ask a person about.") from None
    except AnswerRefused as refused:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "not_held",
                "message": f"#{row['number']} is not waiting for an automated answer, so it is already with a person.",
                "outcome": refused.outcome,
            },
        ) from None
    if moved:
        from app.services.issue_reply_notify import NO_LONGER_WAITING, clear_awaiting

        clear_awaiting(row["id"], NO_LONGER_WAITING)
    return {"report": repo.get(row["id"])}


@router.post("/api/issues/{issue_id}/escalate", response_model=IssueEscalated)
async def escalate_issue(
    issue_id: str,
    user: dict = Depends(get_current_user),
    repo: Any = Depends(_issues_repo),
):
    """Ask for a person: send a report held for an automated answer to its responder at once.

    For the reporter or a participant, while the report waits for an automated answer or on its reporter after one;
    a report waiting on its reporter returns to open. `409 not_held` (with the hold's `outcome`) once the report is
    with a person; `404 not_found` for a report the caller cannot ask about.
    """
    return await run_in_threadpool(_escalate, repo, issue_id, user)


def _manages_participants(row: dict, user: Any) -> bool:
    return row["created_by"] == _reporter(user)[0] or _staffs(row, user)


def _require_manages_participants(row: dict, user: Any) -> None:
    if not _manages_participants(row, user):
        raise _err(
            403,
            "cannot_add_participants",
            "Only the reporter, the report's responders and admins add people to a report.",
        )


def _participants_view(repo: Any, row: dict, user: Any, *, staff: bool) -> tuple[dict, list[dict] | None]:
    caller = _reporter(user)[0]
    manages = staff or row["created_by"] == caller
    people = [{**p, "you": p["user_id"] == caller} for p in repo.list_participants(row["id"])]
    view = {"people": people, "max": MAX_PARTICIPANTS, "can_invite": manages, "can_remove": manages}
    return view, repo.participant_history(row["id"]) if staff else None


@router.post("/api/issues/{issue_id}/participants", response_model=IssueParticipantAdded)
def add_participant(
    issue_id: str,
    body: IssueParticipantAdd,
    background: BackgroundTasks,
    user: dict = Depends(get_current_user),
    repo: Any = Depends(_issues_repo),
):
    """Add a user of this instance to a report as a participant.

    The reporter, a responder of the report or an admin may add one; anyone else who can see the report gets
    `403 cannot_add_participants`. The participant sees the report as the reporter does (its comments, page and
    screenshot), replies on it, gets its reply and status notifications and finds it under Shared with me.
    `404 participant_user_not_found` for an email no active user has; `409 participant_is_reporter` for the
    reporter; `409 participant_cannot_see` when the report needs an access right the user lacks;
    `409 participants_full` past 20 participants. Adding someone already on the report answers
    `added: false`.
    """
    row = _owned_or_admin(repo, issue_id, user)
    _require_manages_participants(row, user)
    from src.repositories import users_repo

    email = body.email.strip()
    invitee = users_repo().get_by_email_ci(email)
    if invitee is None or invitee.get("active") is False:
        raise _err(
            404,
            "participant_user_not_found",
            f"No user with the email {email!r} on this instance.",
            hint="Only people who use this instance can take part in a report.",
        )
    if not may_see(row, invitee["id"]):
        raise _err(
            409,
            "participant_cannot_see",
            f"{email} cannot see report #{row['number']}: it needs an access right they do not hold.",
        )
    from src.repositories.issue_reports_pg import IssueParticipantIsReporter, IssueParticipantsFull

    actor_id = _reporter(user)[0]
    try:
        added = repo.add_participant(row["id"], invitee["id"], added_by=actor_id, cap=MAX_PARTICIPANTS)
    except IssueParticipantIsReporter:
        raise _err(409, "participant_is_reporter", f"{email} filed report #{row['number']}.") from None
    except IssueParticipantsFull as full:
        raise _err(
            409,
            "participants_full",
            f"Report #{row['number']} already has {full.cap} participants, the most it takes.",
            hint="Remove someone first: agnes issue participants remove <report> <email>",
        ) from None
    from src.audit_helpers import log_safe

    log_safe(
        user_id=actor_id,
        action="issue.participant_added",
        resource=row["id"],
        params={"participant_id": invitee["id"], "added": added},
    )
    if added:
        from app.services.issue_reply_notify import notify_participant_added
        from app.services.support_sender import send_pending_participants

        background.add_task(notify_participant_added, row, invitee["id"])
        background.add_task(send_pending_participants, issue_id=row["id"])
    person = next((p for p in repo.list_participants(row["id"]) if p["user_id"] == invitee["id"]), None)
    if person is None:
        raise _err(409, "participant_changed", f"{email} left report #{row['number']} as they were added.")
    return {"added": added, "participant": {**person, "you": person["user_id"] == actor_id}}


@router.delete("/api/issues/{issue_id}/participants/{participant}", status_code=204)
def remove_participant(
    issue_id: str,
    participant: str,
    background: BackgroundTasks,
    user: dict = Depends(get_current_user),
    repo: Any = Depends(_issues_repo),
):
    """Take a participant off a report: their user id or email.

    A participant can leave (name yourself, or `me`); the reporter, a responder of the report or an admin can
    remove anyone else (`403 cannot_remove_participants` otherwise). `404 participant_not_found` when that person
    does not take part in the report. Every add and removal stays in the history responders and admins see.
    """
    row = _owned_or_admin(repo, issue_id, user)
    caller = _reporter(user)[0]
    target = caller if participant == "me" else participant
    if "@" in target:
        from src.repositories import users_repo

        found = users_repo().get_by_email_ci(target)
        target = found["id"] if found else target
    if target != caller and not _manages_participants(row, user):
        raise _err(
            403,
            "cannot_remove_participants",
            "Only the reporter, the report's responders and admins remove someone else from a report.",
            hint="You can leave it yourself: agnes issue participants leave <report>",
        )
    if not repo.remove_participant(row["id"], target, actor_id=caller):
        raise _err(404, "participant_not_found", f"{participant!r} does not take part in report #{row['number']}.")
    from src.audit_helpers import log_safe

    log_safe(
        user_id=caller,
        action="issue.participant_removed",
        resource=row["id"],
        params={"participant_id": target, "left": target == caller},
    )
    from app.services.issue_reply_notify import LEFT_REPORT, clear_awaiting
    from app.services.support_sender import send_pending_participants

    background.add_task(clear_awaiting, row["id"], LEFT_REPORT, user_id=target)
    background.add_task(send_pending_participants, issue_id=row["id"])


@router.get("/api/issues/{issue_id}/participant-search", response_model=IssuePeopleSearchResponse)
def search_participant_candidates(
    issue_id: str,
    q: str = Query(...),
    limit: int = Query(default=10, ge=1, le=10),
    user: dict = Depends(get_current_user),
    repo: Any = Depends(_issues_repo),
):
    """Type-ahead behind the report's Add a participant picker: active users of this instance whose name or email
    contains `q`, as `{data: [{user_id, email, name}]}`, leaving out the caller, the reporter and anyone who cannot
    see the report.

    Only for who may add people to the report (the reporter, a responder of the report or an admin;
    `403 cannot_add_participants` for anyone else who can see it), with their own credential
    (`403 principal_not_supported` for an agent or a shared session). `q` must be 2-64 characters after trimming
    (`422 invalid_query`); `limit` defaults to and is capped at 10; 30 people searches a minute per user
    (`429 rate_limited`).
    """
    if not isinstance(user, dict):
        raise _err(
            403,
            "principal_not_supported",
            "Searching people needs a person's own credential, not an agent or shared-session one.",
        )
    row = _owned_or_admin(repo, issue_id, user)
    _require_manages_participants(row, user)
    found = find_people("issue-participant-search", _reporter(user)[0], q, limit)
    return {"data": [p for p in found if p["user_id"] != row["created_by"] and may_see(row, p["user_id"])]}


@router.post("/api/issues/{issue_id}/comments", status_code=201, response_model=IssueComment)
async def add_comment(
    issue_id: str,
    body: CommentCreate,
    request: Request,
    background: BackgroundTasks,
    user: dict = Depends(get_current_user),
    repo: Any = Depends(_issues_repo),
):
    """Add a public comment — the reporter or a participant follows up, or an admin or responder replies.

    ``author_kind`` is derived here and never taken from the caller: ``reporter`` when the author filed the
    report, ``admin`` for an admin or a responder of the report, ``participant`` for someone who takes part
    in it. All three reach the support tracker; ``support`` is written only by the inbound push.

    ``409 replies_closed`` when the support tracker closed replies without naming a ticket.
    A reply on a closed ticket is stored and moves the report to a follow-up ticket.
    """
    row = _owned_or_admin(repo, issue_id, user)
    # **The text may be empty when files are announced.** A reply that is only
    # a PDF is a message: the file is the answer. `attachment_count` is all
    # this route sees of the files, since they arrive on later requests, and it
    # is already what holds the send for them. Blank text is stored as `""`,
    # never as the whitespace that arrived.
    text = _clean(body.body) or ""
    if not text and not body.attachment_count and not body.attachment_file:
        raise _err(400, "missing_body", "comment body is required")
    if body.attachment_file and body.attachment_count >= _MAX_UPLOADS_PER_COMMENT:
        raise _too_many_uploads()
    attachment = await _chat_attachment(request, user, body.attachment_file) if body.attachment_file else None
    author_id, author_email = _reporter(user)
    kind = "reporter" if row["created_by"] == author_id else "admin" if _staffs(row, user) else "participant"
    comment = _add_comment(
        repo,
        row["id"],
        author_id=author_id,
        author_email=author_email,
        author_kind=kind,
        author_team=await run_in_threadpool(_responder_team, row) if kind == "admin" else None,
        body=text,
        # Persisted for the same reason `screenshot_expected` is on the
        # report: the send queue is the other reader, and without it a worker
        # tick cannot tell a comment awaiting its uploads from any other.
        attachments_expected=body.attachment_count + (1 if attachment else 0),
    )

    from src.audit_helpers import log_safe

    hold_effect = comment.pop("hold_effect", None)
    log_safe(
        user_id=author_id,
        action="issue.comment",
        resource=row["id"],
        params={"author_kind": kind, **({"hold_effect": hold_effect} if hold_effect else {})},
    )
    uploads = [_store_chat_upload(repo, row["id"], comment["id"], *attachment)] if attachment else []
    for upload in uploads:
        log_safe(
            user_id=author_id,
            action="issue.comment_upload",
            resource=row["id"],
            params={"comment_id": comment["id"], "bytes": upload["size_bytes"], "source": "chat_file"},
        )

    await after_comment(background, repo, row, comment, kind=kind, author_id=author_id, hold_effect=hold_effect)
    shown = {**comment, "uploads": uploads}
    await run_in_threadpool(_fill_author_names, [shown])
    return shown


def _notify_resolved_by_reply(repo: Any, issue_id: str, author_id: str | None) -> None:
    from app.services.issue_reply_notify import notify_resolved

    done = repo.get(issue_id)
    if done is not None:
        notify_resolved(done, actor_id=author_id)


async def after_comment(
    background: BackgroundTasks,
    repo: Any,
    row: dict,
    comment: dict,
    *,
    kind: str,
    author_id: str | None,
    hold_effect: str | None = None,
) -> None:
    # Mirror this reply to the support tracker, in the background: the
    # comment is stored either way, and a tracker that is slow or down must
    # not delay or fail the 201 they are waiting on.
    #
    # **An admin's reply goes too, since 2026-09-22.** It used to be held
    # back because the outbound attribution was built from the reporter and
    # would have gone out under their name; the contract now carries the
    # author. `deliver_comment` still decides whether it goes: a comment
    # whose report has not filed yet has nowhere to land and is left for the
    # worker. Scheduled unconditionally because those are the sender's rules
    # to apply, not this route's to duplicate.
    from app.services.support_sender import deliver_comment

    # Registered as a plain sync callable: Starlette's `BackgroundTask` runs a
    # non-coroutine through `run_in_threadpool` itself, so an `async def`
    # wrapper around `to_thread.run_sync` would only re-implement the
    # framework. Same idiom as `app/api/upload.py`. (The report path above is
    # NOT this case — it lives inside a coroutine that needs `anyio.sleep`.)
    background.add_task(deliver_comment, comment)
    from app.services.issue_reply_notify import REPLIED, clear_awaiting, notify_staff_reply
    from app.services.issue_responders import announce_reply, close_reply_items

    if kind != "admin":
        background.add_task(clear_awaiting, row["id"], REPLIED)
        if hold_effect == EFFECT_RESOLVED:
            background.add_task(_notify_resolved_by_reply, repo, row["id"], author_id)
        await run_in_threadpool(announce_reply, row, author_id)
    else:
        await run_in_threadpool(close_reply_items, row["id"], author_id)
        if not await run_in_threadpool(lambda: repo.tracker_holds(row["id"], bound_after=_tracker_bound_after())):
            background.add_task(notify_staff_reply, row, comment)


@router.get("/api/admin/issues", response_model=IssueStaffQueueEnvelope)
async def list_issue_queue(
    status: list[str] = Query(default=[]),
    limit: int = Query(default=100, ge=1),
    offset: int = Query(default=0, ge=0, le=_MAX_OFFSET),
    q: str | None = Query(default=None, max_length=200),
    _admin: dict = Depends(require_admin),
    query: QueueQuery = Depends(queue_query),
    repo: Any = Depends(_issues_repo),
):
    """The full queue across every reporter (admin only).

    `q` keeps the reports whose title, message or reporter holds every word, ignoring case and accents; `#N` also
    matches report N. Reports withheld from the caller stay out of the results. Filters, each repeatable and
    combined with AND across filters and OR within one: `status` (`open`, `awaiting_customer`, `resolved`,
    `active` for every status but resolved, or `all`; none is all), `team` (a responder id, `~triage` for the reports
    waiting for triage or `~none` for those triage never saw or that were resolved while they waited; ignored
    while triage is off), `category` (`~none` for reports with no category), `reporter` (a user id),
    `parked=true` (the send to the support tracker failed), `created` (`7d`, `30d`, `90d` or `365d`).
    `order=created` lists the newest reports first instead of the most recent activity. `facets=true` adds, on the first page, how many reports each value of
    each filter would show with the other filters kept, counted over the same reports the list may show.
    """
    from app.web.route_helpers import support_mirror_gap, support_tracker_categorizes

    st, lim = _status_or_400(status), _clamp(limit)
    hidden = withheld_filters(_admin)

    def page() -> dict[str, Any]:
        rubric = active_rubric()
        filters = _queue_filters(query, rubric)
        categorizes = support_tracker_categorizes()
        wanted = _wanted(query, offset, *_STAFF_FACETS, categorizes=categorizes)
        envelope = _queue_page(
            query,
            offset,
            lambda: repo.list_all(status=st, limit=lim, q=q, offset=offset, filters=filters, **hidden),
            lambda: repo.count_all(status=st, q=q, filters=filters, **hidden),
            lambda: _labelled(
                repo.facets_all(wanted=wanted, status=st, q=q, filters=filters, **hidden), rubric, names=True
            ),
            lim,
        )
        return {
            **_staff_envelope(envelope),
            "categorizes": categorizes,
            "mirror_gap": [{"name": name, "why": why} for name, why in support_mirror_gap()],
        }

    return await run_in_threadpool(page)


@router.post("/api/admin/issues/{issue_id}/resolve")
@refreshes_admin_queue
async def resolve_issue(
    issue_id: str,
    body: IssueResolve,
    admin: dict = Depends(require_admin),
    repo: Any = Depends(_issues_repo),
):
    """Close one report, on the record (admin only).

    404 when it does not exist; 409 when somebody already resolved it — the
    repository's guarded transition refuses to overwrite the first admin's
    note, so the queue never loses who actually fixed the thing.
    """
    row = repo.get(issue_id)
    if row is None or _is_withheld(row, admin):
        raise _err(404, "issue_not_found", f"No issue {issue_id!r}.", hint="Find the id: agnes admin issue list")
    return await run_in_threadpool(_resolve_report, repo, row, admin, body)


def _changed_meanwhile(row: dict) -> HTTPException:
    message, hint = _REASSIGN_REFUSALS[REFUSED_CHANGED]
    return _err(409, REFUSED_CHANGED, message.format(n=row["number"]), hint=hint)


def _resolve_report(
    repo: Any,
    row: dict,
    actor: dict,
    body: IssueResolve,
    *,
    version: int | None = None,
    audited: bool = True,
) -> dict:
    from src.repositories.issue_reports_pg import IssueAlreadyResolved, IssueChangedMeanwhile, IssueExternallyManaged

    try:
        done = repo.resolve(
            row["id"],
            resolved_by=actor.get("email") or actor.get("id"),
            resolution_note=_clean(body.resolution_note),
            actor_id=actor.get("id"),
            triage_version=version,
        )
    except IssueChangedMeanwhile as changed:
        raise _changed_meanwhile(row) from changed
    except IssueExternallyManaged as owned:
        # A report mirrored to a configured external tracker is that
        # tracker's to close. Resolving it here would produce a state nothing
        # sends onward, and the next inbound push would carry the tracker's
        # own status with a newer timestamp, clear the fence, and flip the
        # report back — losing the resolution and stranding the note on a
        # report that reads as open.
        #
        # Decided by the repository's guarded UPDATE, not by a read here: the
        # outbound filing that sets `external_key` can commit between a check
        # and the write. Refused exactly when it would be overwritten — a
        # report with no key (no tracker configured, before the cutover, or a
        # send that has not landed) still resolves locally, which is what
        # keeps this usable on an instance that mirrors nothing.
        raise _err(
            409,
            "externally_managed",
            f"#{row['number']} is tracked as {owned.external_key} and is resolved there, not here.",
            # The recovery is named HERE because this refusal is where an
            # admin meets the trap. Before the unlink route existed the
            # first line was the whole answer, and a report whose key was
            # set wrongly — a wrong `issue_id` pushed, or a tracker that no
            # longer exists — had no ending but SQL.
            hint=(
                "Close it in the support tracker; the change syncs back automatically. "
                f"If no tracker holds it any more: agnes admin issue unlink {row['number']} --reason '<why>'"
            ),
        ) from owned
    except IssueAlreadyResolved as exc:
        # Re-read: `row` was fetched while the report was still open, so it
        # carries no resolver and no timestamp. Formatting the conflict from
        # it told the losing admin "#42 was already resolved by None at None"
        # — the one thing this response exists to say, missing (review
        # on #2402).
        winner = repo.get(row["id"]) or row
        by, at = winner.get("resolved_by"), winner.get("resolved_at")
        detail = f" by {by}" if by else ""
        when = f" at {at}" if at else ""
        raise _err(409, "already_resolved", f"#{row['number']} was already resolved{detail}{when}") from exc

    if done is None:
        raise _not_found(row["id"])
    from src.audit_helpers import log_safe

    if audited:
        log_safe(user_id=actor.get("id"), action="issue.resolved", resource=row["id"], params={})
    from app.services.issue_reply_notify import notify_resolved
    from app.services.issue_responders import RESOLVED, close_items

    close_items(row["id"], RESOLVED)
    from app.api.knowledge_reports import settle_reports_for_issue

    settle_reports_for_issue(row["id"], actor.get("id"))
    notify_resolved(done, actor_id=actor.get("id"))
    return done


@router.post("/api/issues/{issue_id}/resolve", response_model=IssueQueueRow)
@refreshes_admin_queue
async def resolve_assigned_issue(
    issue_id: str,
    body: IssueAssignedResolve,
    user: dict = Depends(get_current_user),
    repo: Any = Depends(_issues_repo),
):
    """Close a report assigned to a responder group the caller is in, or any report as admin.

    The admin Resolve with the responder grant: the same refusals (`409 externally_managed` for a report the support
    tracker holds, `409 already_resolved`). `version` is the `triage.version` the caller read: a report reassigned,
    declined or triaged since then answers `409 changed_meanwhile`, so a former responder cannot resolve a report that
    moved away from them. Needs responder queues on (`404 not_found`); `404 issue_not_found` for a report the caller
    does not respond to.
    """
    row, seen = await run_in_threadpool(_staffed, repo, issue_id, user)
    if seen is not None and seen["version"] != body.version:
        raise _changed_meanwhile(row)
    version = body.version if seen is not None else None
    return await run_in_threadpool(_resolve_report, repo, row, user, body, version=version)


_AWAITING_REFUSALS: dict[str, tuple[str, str]] = {
    "resolved": (REFUSED_RESOLVED, "#{n} is resolved. Only an open report waits on its reporter."),
    "awaiting_customer": ("already_awaiting", "#{n} is already waiting on its reporter."),
    "open": ("not_awaiting", "#{n} is not waiting on its reporter."),
}


def _set_awaiting(repo: Any, row: dict, actor: dict, waiting: bool, *, version: int | None = None) -> dict:
    from src.repositories.issue_reports_pg import IssueChangedMeanwhile, IssueExternallyManaged, IssueStatusNotMovable

    try:
        done = repo.set_awaiting(
            row["id"],
            waiting=waiting,
            actor_id=actor.get("id"),
            triage_version=version,
            bound_after=_tracker_bound_after(),
        )
    except IssueChangedMeanwhile as changed:
        raise _changed_meanwhile(row) from changed
    except IssueExternallyManaged as owned:
        where = (
            f"is tracked as {owned.external_key}"
            if owned.external_key
            else "is with the support tracker, or may still go there"
        )
        raise _err(
            409,
            "externally_managed",
            f"#{row['number']} {where}, which sets its status. Support asks the reporter there.",
        ) from owned
    except IssueStatusNotMovable as stuck:
        code, message = _AWAITING_REFUSALS[stuck.status]
        raise _err(409, code, message.format(n=row["number"])) from stuck
    if done is None:
        raise _not_found(row["id"])

    from src.audit_helpers import log_safe

    log_safe(user_id=actor.get("id"), action="issue.awaiting_reporter", resource=row["id"], params={"waiting": waiting})
    from app.services.issue_reply_notify import NO_LONGER_WAITING, clear_awaiting, notify_awaiting
    from app.services.issue_responders import close_reply_items

    if waiting:
        close_reply_items(done["id"], actor.get("id"))
        notify_awaiting(done, actor_id=actor.get("id"))
    else:
        clear_awaiting(done["id"], NO_LONGER_WAITING)
    return done


@router.post("/api/admin/issues/{issue_id}/awaiting-reporter", response_model=IssueQueueRow)
@refreshes_admin_queue
async def mark_awaiting_reporter(
    issue_id: str,
    body: IssueAwaitingReporter,
    admin: dict = Depends(require_admin),
    repo: Any = Depends(_issues_repo),
):
    """Mark an open report as waiting on its reporter, or take that back (admin only).

    The reporter and the participants are notified when it is marked, not when it is taken back. A reply from the
    reporter or a participant returns it to open. `409 externally_managed` for a report the support tracker holds
    (the tracker sets its status), `409 report_resolved`, `409 already_awaiting`, `409 not_awaiting`.
    """
    row = await run_in_threadpool(repo.get, issue_id)
    if row is None or _is_withheld(row, admin):
        raise _err(404, "issue_not_found", f"No issue {issue_id!r}.", hint="Find the id: agnes admin issue list")
    return await run_in_threadpool(_set_awaiting, repo, row, admin, body.waiting)


@router.post("/api/issues/{issue_id}/awaiting-reporter", response_model=IssueQueueRow)
@refreshes_admin_queue
async def mark_assigned_awaiting_reporter(
    issue_id: str,
    body: IssueAssignedAwaitingReporter,
    user: dict = Depends(get_current_user),
    repo: Any = Depends(_issues_repo),
):
    """Mark a report assigned to a responder group the caller is in as waiting on its reporter, or take that back.

    The admin route with the responder grant and the same refusals. `version` is the `triage.version` the caller
    read: a report that moved since answers `409 changed_meanwhile`. Needs responder queues on
    (`404 not_found`); `404 issue_not_found` for a report the caller does not respond to.
    """
    row, seen = await run_in_threadpool(_staffed, repo, issue_id, user)
    if seen is not None and seen["version"] != body.version:
        raise _changed_meanwhile(row)
    version = body.version if seen is not None else None
    return await run_in_threadpool(_set_awaiting, repo, row, user, body.waiting, version=version)


_TRACKER_REFUSALS: dict[str, str] = {
    REFUSED_RESTRICTED: "This instance keeps #{n} inside it, so it does not go to the support tracker.",
    REFUSED_TRACKER_UNAVAILABLE: (
        "This instance does not send #{n} to the support tracker: the tracker is not configured, or the report "
        "was filed before the cutover."
    ),
    REFUSED_WITHDRAW_PENDING: (
        "#{n} is still being withdrawn from support. Send it back once support has answered the withdrawal."
    ),
}

_REASSIGN_REFUSALS: dict[str, tuple[str, str | None]] = {
    REFUSED_CHANGED: ("#{n} changed meanwhile. Reload it and decide again.", None),
    REFUSED_NOT_TRIAGED: ("#{n} has no responder yet; triage assigns one first.", None),
    REFUSED_RESOLVED: ("#{n} is resolved. Only an open report moves to another responder.", None),
    REFUSED_SAME: ("#{n} is already with that responder.", None),
    REFUSED_WITHDRAW: (
        (
            "#{n} is linked to a support tracker ticket but is not with the support tracker, so it cannot be "
            "withdrawn from here."
        ),
        "Ask support to decline it on the ticket: a declined report comes back to the coordinators.",
    ),
    REFUSED_WITHDRAWN: ("#{n} was withdrawn from support but is still with the support tracker.", None),
    REFUSED_DECLINED: ("Support declined #{n} but it is still with the support tracker.", None),
    REFUSED_WITHDRAW_PENDING: (_TRACKER_REFUSALS[REFUSED_WITHDRAW_PENDING], None),
    REFUSED_RELINK_PENDING: (
        "#{n} is being sent to support again. Reassign it once support has answered.",
        None,
    ),
}


@router.post("/api/issues/{issue_id}/reassign", response_model=IssueReassignResult)
async def reassign_issue(
    issue_id: str,
    body: IssueReassign,
    background: BackgroundTasks,
    user: dict = Depends(get_current_user),
    repo: Any = Depends(_issues_repo),
):
    """Move a report to another responder of the rubric, with a reason, on the record.

    A member of the responder group that has the report, or an admin. `version` is the `triage.version` the caller
    read: a report reassigned, declined or triaged since then answers `409 changed_meanwhile`, so two people acting at
    once cannot both win. Moving it to the support tracker sends it there through the usual send path. Moving a report
    the support tracker holds on a ticket to a group or the coordinators withdraws it: the ticket's key is released
    here at once (nothing more is sent to it or taken from it), the tracker is told to close the ticket as withdrawn,
    and the report's link is cleared when it answers. A report linked to a ticket that is not with the support
    tracker answers `409 withdraw_not_available`. Moving a report support declined, or one withdrawn here, to the
    support tracker is a relink: the key's release is lifted at once, the tracker is asked to take the report
    again (it reopens its ticket or opens a follow-up), and the report is linked to the key it answers;
    `relinked_key` names the released key. A withdraw still unanswered refuses it with `409 withdraw_pending`, and
    a report being sent to support again cannot move until the tracker answers (`409 relink_pending`). Other
    refusals: `400 missing_reason`, `400 unknown_responder`,
    `409 restricted_report` (a report this instance withholds from outside services cannot go to the support
    tracker), `409 tracker_unavailable` (no tracker configured, or a report filed before the cutover),
    `409 declined_by_support` (support declined it) and `409 withdrawn_from_support` (it was withdrawn from support),
    both when the report is still with the support tracker, `409 responder_cannot_see` (a report filed from a page
    that needs a right, moved to a team where nobody holds it),
    `409 not_triaged`, `409 report_resolved`, `409 same_responder`. Needs responder queues on (`404 not_found`).
    """
    from src.issue_triage import ReassignRefused
    from src.repositories import issue_triage_repo

    row, seen = await run_in_threadpool(_staffed, repo, issue_id, user)
    if seen is not None and seen["version"] != body.version:
        raise _changed_meanwhile(row)
    reason = _clean(body.reason)
    if not reason:
        raise _err(400, "missing_reason", "reason is required: it is what the responder history records")
    rubric = active_rubric()
    target = next((r for r in live_targets(rubric) if r.id == body.to), None) if rubric else None
    if target is None:
        raise _err(400, "unknown_responder", f"No responder {body.to!r} in the rubric.")
    if target.kind == "support_tracker":
        from app.services.issue_responders import tracker_refusal

        refusal = await run_in_threadpool(tracker_refusal, row)
        if refusal is not None:
            raise _err(409, refusal, _TRACKER_REFUSALS[refusal].format(n=row["number"]))
    from app.services.issue_responders import sees_report

    if not await run_in_threadpool(sees_report, target, row):
        raise _err(
            409,
            "responder_cannot_see",
            f"#{row['number']} was filed from a page that needs a right, and nobody in {target.name} holds it.",
            hint="Leave it with the coordinators, or grant the right to someone in that team first.",
        )
    try:
        moved = await run_in_threadpool(
            lambda: issue_triage_repo().reassign(
                row["id"],
                responder=target,
                reason=reason,
                actor_id=user["id"],
                version=body.version,
            )
        )
    except ReassignRefused as refused:
        message, hint = _REASSIGN_REFUSALS[refused.code]
        raise _err(409, refused.code, message.format(n=row["number"]), hint=hint) from refused

    from src.audit_helpers import log_safe

    log_safe(
        user_id=user["id"],
        action="issue.reassigned",
        resource=row["id"],
        params={
            "to": target.id,
            "to_kind": target.kind,
            "version": moved.version,
            **({"withdrawn_key": moved.withdrawn_key} if moved.withdrawn_key else {}),
            **({"relinked_key": moved.relinked_key} if moved.relinked_key else {}),
        },
    )
    from app.services.issue_reply_notify import NO_LONGER_WAITING, clear_awaiting
    from app.services.issue_responders import announce_assignment, responder_ref

    await run_in_threadpool(announce_assignment, row, target, moved.version)
    if target.kind == "support_tracker" and row["status"] == "awaiting_customer":
        background.add_task(clear_awaiting, row["id"], NO_LONGER_WAITING)
    if moved.relinked_key:
        from app.services.support_sender import deliver_relink

        background.add_task(deliver_relink, row["id"])
    elif target.kind == "support_tracker":
        from app.services.support_sender import deliver_report

        background.add_task(deliver_report, row["id"])
    if moved.withdrawn_key:
        from app.services.support_sender import deliver_withdraw

        background.add_task(deliver_withdraw, row["id"])
    return {
        "number": row["number"],
        "version": moved.version,
        "responder": responder_ref(target),
        "withdrawn_key": moved.withdrawn_key,
        "relinked_key": moved.relinked_key,
    }


_DUPLICATE_REFUSALS: dict[str, tuple[str, str | None]] = {
    REFUSED_SAME_REPORT: ("#{n} cannot be a duplicate of itself.", None),
    REFUSED_ORIGINAL_IS_DUPLICATE: (
        "#{o} is itself a duplicate of #{root}.",
        "Mark #{n} a duplicate of #{root} instead.",
    ),
    REFUSED_HAS_DUPLICATES: (
        "#{n} has duplicates of its own, so it stays the report they are tracked in.",
        "Mark #{o} a duplicate of #{n} instead.",
    ),
    REFUSED_ORIGINAL_RESOLVED: (
        "#{o} is resolved, so #{n} cannot be tracked there.",
        "Reassign or resolve #{n} instead, or mark it a duplicate of an open report.",
    ),
    REFUSED_WITHDRAW: (
        (
            "#{n} is linked to a support tracker ticket but is not with the support tracker, so it cannot be "
            "withdrawn from here."
        ),
        "Ask support to close the ticket. Withdrawing needs the report with the support tracker.",
    ),
    REFUSED_RELINK_PENDING: (_REASSIGN_REFUSALS[REFUSED_RELINK_PENDING][0], None),
    REFUSED_CHANGED: _REASSIGN_REFUSALS[REFUSED_CHANGED],
    REFUSED_NOT_TRIAGED: _REASSIGN_REFUSALS[REFUSED_NOT_TRIAGED],
    REFUSED_RESOLVED: ("#{n} is resolved. Only an open report is marked a duplicate.", None),
}


@router.post("/api/issues/{issue_id}/duplicate", response_model=IssueDuplicateResult)
async def mark_duplicate(
    issue_id: str,
    body: IssueDuplicateMark,
    background: BackgroundTasks,
    user: dict = Depends(get_current_user),
    repo: Any = Depends(_issues_repo),
):
    """Mark a report a duplicate of another, the original, with a reason, on the record.

    A member of the responder group that has the report, or an admin, who can also see the original. `version` is
    the `triage.version` the caller read (`409 changed_meanwhile` when it moved since). In one transaction the
    duplicate is resolved here (its reporter reads "Tracked in #N", and replies on it answer `409 marked_duplicate`),
    and its reporter and participants join the original as participants up to its 20: whoever would pass the limit
    (`limit`) or cannot see the original (`no_access`) is left out, listed in `left_out` and in the original's
    participant history. A duplicate the support tracker holds on a ticket is withdrawn from it (`withdrawn_key`):
    the ticket is closed as withdrawn with a reason naming the original, and the report moves to the coordinators.
    The mark and its reason are in both reports' responder history. Refusals: `400 missing_reason`,
    `403 cannot_add_participants` (the caller may not add people to the original: only its reporter, its
    responders and admins can), `404 issue_not_found` (either report), `409 same_report`,
    `409 original_is_duplicate` (mark it a duplicate of that report's original instead), `409 has_duplicates` (other
    reports are tracked in it: mark the original a duplicate of it instead), `409 original_resolved`,
    `409 withdraw_not_available` (it is linked to a ticket but not with the support tracker), `409 relink_pending`,
    `409 not_triaged`, `409 report_resolved`. Needs responder queues on (`404 not_found`).
    """
    from src.issue_duplicates import DuplicateRefused

    row, _ = await run_in_threadpool(_staffed, repo, issue_id, user)
    reason = _clean(body.reason)
    if not reason:
        raise _err(400, "missing_reason", "reason is required: it is what the responder history records")
    original = await run_in_threadpool(_owned_or_admin, repo, body.of.strip(), user)
    if not await run_in_threadpool(_manages_participants, original, user):
        raise _err(
            403,
            "cannot_add_participants",
            f"Marking #{row['number']} a duplicate adds its people to #{original['number']}, and only that report's "
            "reporter, its responders and admins add people to it.",
        )
    rubric = active_rubric()
    if rubric is None:
        raise _queues_off()
    from src.issue_triage import default_responder

    try:
        marked = await run_in_threadpool(
            lambda: repo.mark_duplicate(
                row["id"],
                original_id=original["id"],
                reason=reason,
                actor_id=user["id"],
                resolved_by=user.get("email") or user["id"],
                version=body.version,
                default_responder=default_responder(rubric),
            )
        )
    except DuplicateRefused as refused:
        message, hint = _DUPLICATE_REFUSALS[refused.code]
        names = {"n": row["number"], "o": original["number"], "root": refused.original_number}
        if refused.code == REFUSED_ORIGINAL_IS_DUPLICATE and (
            refused.original_number == row["number"]
            or not await run_in_threadpool(_sees, repo, str(refused.original_number), user)
        ):
            message, hint = "#{o} is itself a duplicate of another report.", None
        raise _err(409, refused.code, message.format(**names), hint=hint.format(**names) if hint else None) from refused

    from src.audit_helpers import log_safe

    log_safe(
        user_id=user["id"],
        action="issue.marked_duplicate",
        resource=row["id"],
        params={
            "original_id": original["id"],
            "version": marked.version,
            "added": len(marked.added),
            "left_out": len(marked.left_out),
            **({"withdrawn_key": marked.withdrawn_key} if marked.withdrawn_key else {}),
        },
    )
    from app.services.issue_reply_notify import clear_awaiting, notify_participant_added
    from app.services.issue_responders import RESOLVED, close_items
    from app.services.support_sender import send_pending_participants

    await run_in_threadpool(close_items, row["id"], RESOLVED)
    background.add_task(clear_awaiting, row["id"], RESOLVED)
    for user_id in marked.added:
        background.add_task(notify_participant_added, original, user_id)
    if marked.added:
        background.add_task(send_pending_participants, issue_id=original["id"])
    if marked.withdrawn_key:
        from app.services.support_sender import deliver_withdraw

        background.add_task(deliver_withdraw, row["id"])
    return {
        "number": row["number"],
        "version": marked.version,
        "duplicate_of": {"id": original["id"], "number": original["number"]},
        "withdrawn_key": marked.withdrawn_key,
        "added": list(marked.added),
        "left_out": [asdict(p) for p in marked.left_out],
    }


@router.post("/api/admin/issues/{issue_id}/unlink-external")
async def unlink_external(
    issue_id: str,
    body: IssueUnlinkExternal,
    admin: dict = Depends(require_admin),
    repo: Any = Depends(_issues_repo),
):
    """Release a report from the external tracker that owns its status.

    The counterpart to ``resolve()``'s ``409 externally_managed``. Setting
    ``external_key`` hands a report's status to the tracker; until this
    route existed nothing handed it back, so a key set wrongly — a sender
    pushing the wrong ``issue_id``, a tracker that was decommissioned — left
    the report unresolvable on REST, CLI, MCP and ``/admin/issues`` alike,
    with SQL against the database as the only recovery.

    **Admin only, and a ``reason`` is required.** Clearing the key hands the
    report's status back to the local Resolve, which is a deliberate act; the
    reason is the only thing the audit row can say about why.

    **It releases rather than severs.** A tracker that still holds the item
    re-asserts ownership on its next push, so an unnecessary unlink undoes
    itself — which is also why this is safe to offer at all.

    **``/admin/issues`` offers this, and the ``reason`` is what keeps it
    deliberate** — the page's Clear button ships disabled, prefills nothing,
    and arms only from what an admin has typed. The banner named the CLI
    command instead until a permanently-stamped report needed releasing from
    the web. Such a report usually still resolves locally (``resolve()``
    guards on ``external_key``, and ``mark_external_error`` will not stamp a
    row that has one) — but nothing else puts it back in the send queue once
    the cause is fixed, and an inbound push can COALESCE a key onto a parked
    row without clearing the stamp, after which Resolve refuses it too.

    ``404`` when there is no such report, ``409 not_externally_managed``
    when nothing was linked — never a silent 200, which would put an audit
    row on the record for an unlink that released nothing.
    """
    from src.repositories.issue_reports_pg import IssueNotExternallyManaged

    reason = _clean(body.reason)
    if not reason:
        raise _err(400, "missing_reason", "reason is required — it is what the audit trail records")
    row = repo.get(issue_id)
    if row is None or _is_withheld(row, admin):
        raise _err(404, "issue_not_found", f"No issue {issue_id!r}.", hint="Find the id: agnes admin issue list")
    try:
        done = repo.clear_external_link(row["id"])
    except IssueNotExternallyManaged as exc:
        # The status comes off the EXCEPTION, read under the row lock that
        # decided the refusal — never re-read here. `row` was fetched before
        # the clear and a report with no key is one a concurrent local
        # Resolve can close; but a re-read is no better, because that Resolve
        # can just as easily land AFTER it. Only the locked read is not
        # racing anything (Devin review, round 3).
        raise _err(
            409,
            "not_externally_managed",
            f"#{row['number']} is not linked to an external tracker — there is nothing to clear.",
            # Conditional on the status, because an unlink leaves it alone:
            # a report the tracker had already resolved stays resolved, and
            # pointing its admin at Resolve sends them to a second 409
            # (`already_resolved`) for the report they are trying to
            # understand.
            hint=(
                "It is already resolved; nothing further is needed."
                if exc.status == "resolved"
                else "It already resolves locally: agnes admin issue resolve " + str(row["number"])
            ),
        ) from exc
    if done is None:  # deleted between the read and the clear
        raise _err(404, "issue_not_found", f"No issue {issue_id!r}.")

    from src.audit_helpers import log_safe

    log_safe(
        user_id=admin.get("id"),
        action="issue.external_unlinked",
        resource=row["id"],
        params={"external_key": done["cleared_external_key"], "reason": reason},
    )
    await run_in_threadpool(request_refresh)
    return done
