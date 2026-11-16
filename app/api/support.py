"""Inbound receiver for an external support tracker — ``POST /api/support/changes``.

The other half of the ``support`` config block (``app/support_config.py``).
An instance mirrors its issue reports to a configured tracker; when something
changes there, the tracker pushes a snapshot here and this route applies it to
``issue_reports`` / ``issue_comments``.

Vendor-neutral throughout (``CONTRIBUTING.md`` -> "Vendor-agnostic public
repo"): a configured endpoint and a shared secret, never a named product.

Eight things about this route, each of which has a failure mode behind it:

* **200 means durably applied.** A non-2xx costs the sender nothing — its
  sweep re-pushes whatever did not land — while a premature 200 loses the
  change in silence, because the sender never re-sends what it believes
  arrived. So the whole batch is validated first and each change is applied
  in its own transaction before the response is built.

* **The push secret is checked before ANY repository is resolved**, which is
  deliberately the opposite of ``app/api/issues.py``, where the repo is a
  FastAPI dependency so a DuckDB instance answers a typed 501 rather than a
  422. Here auth comes first, so an unauthenticated caller learns nothing
  about this instance — not even which app-state backend it runs. It is also
  what keeps the mutation parity sweep clean with no exemption: with no
  secret configured both backends answer the same 503.

* **Unconfigured is 503**, not 404 and not 401. An operator who has not set
  ``AGNES_SUPPORT_PUSH_SECRET`` has a misconfiguration; saying so beats
  pretending the route is absent or that the caller guessed wrong. Same
  posture as ``app/api/jira_webhooks.py``'s missing-secret branch.

* **``author_kind`` is taken from the sender and refused if unrecognised.**
  The sender classifies identity-first: on an instance whose reporter holds a
  staff account, re-deriving the kind locally would label that reporter's own
  emailed reply as support in their own thread. Defaulting an unknown value
  picks one of those two lies silently; a 400 is visible.

* **A comment's attachments arrive as REFS, never as bytes.** The push names
  each file (id, filename, media type, size) and this instance fetches the
  bytes afterwards, through the outbound credentials it already holds. A
  thread carrying three screenshots therefore costs the same push as one
  carrying none, and a push that is refused for any other reason has not
  moved a single byte of anybody's file.

* **The sender's ``admin`` is stored as ``support``**, since 2026-09-22, and
  that is a translation rather than a re-derivation. The kind still comes from
  the sender; only its name is mapped into the vocabulary this side stores,
  because ``admin`` already means something else here — an administrator of
  THIS instance, who on a customer-run instance is the customer's own staff.
  One word for both badged a tracker agent's reply **Admin** to a reporter who
  administers nothing.

  **It is allowed because it is total.** This route is the only path that
  writes an externally supplied ``author_kind``: ``apply_external_change`` has
  exactly one caller, below, and its only client is the tracker-side app,
  which emits two values and never ``support``. So every ``admin`` that
  reaches here is a tracker-side agent.

  The alternative was for that sender to put ``support`` on the wire, which is
  the ``awaiting_customer`` ordering exactly: this receiver validates a batch
  whole, so an instance that had not shipped the new value yet would refuse
  every change in the push, and "running on every mirroring instance" is not a
  fact any deploy can check.

  **``support`` is accepted anyway, as itself**, which is what gives the
  translation an exit rather than making it permanent. Refusing it would have
  left one wire word meaning opposite parties depending on direction, for
  ever. Accepting it costs one entry and means that the day a sender is known
  to be new enough to say the word this side stores, it can, and the alias
  goes.

* **A removal is a tombstone, never a reconciliation.** ``removed_attachments``
  names the files support deleted, read from the ticket's own changelog. An
  id merely missing from a snapshot means nothing: the sender's read of the
  ticket's files returns empty on failure by design, so treating absence as
  removal would let one failed read wipe a thread's pictures.

* **An unknown issue is skipped, not fatal.** A report deleted locally must
  not wedge the rest of the batch: the sweep would re-push the same batch
  every hour and every other change in it would fail behind the one that
  cannot apply.
"""

from __future__ import annotations

import hmac
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from app import support_config
from src.models.issue_reports import (
    ATTACHMENT_ID_RE,
    IGNORED_CHANGE_REASONS,
    ISSUE_STATUSES,
    TRACKER_ATTACHMENT_ID_RE,
    WIRE_AUTHOR_KINDS,
)
from src.wallet.storable import storable_text

logger = logging.getLogger(__name__)

router = APIRouter(tags=["support"])

#: The only contract this endpoint speaks. A sender on a newer one is refused
#: rather than best-effort parsed: a field whose meaning changed would be
#: applied under its old meaning, silently.
CONTRACT_VERSION = 1

_MAX_BODY_BYTES = 5 * 1024 * 1024

_MAX_COMMENT_BODY = 65_536
_MAX_ID = 128
_MAX_NAME = 300

#: How many files one comment may name. A ref costs nothing to store and the
#: bytes are fetched afterwards, so this bounds abuse rather than a real
#: reply — an agent attaching more than a couple of screenshots to one
#: message is already unusual, and a push naming thousands would have this
#: instance fetch them one at a time for as long as it took.
_MAX_ATTACHMENTS = 25

#: How many removed file ids one change may carry. The tracker keeps its
#: removals in the ticket's changelog and the sender re-sends every one of
#: them on every push of that ticket, so this bounds a ticket's whole history
#: of deletions rather than one moment's; a ticket with hundreds of deleted
#: attachments is already unusual, and each id costs one indexed update.
_MAX_REMOVED_ATTACHMENTS = 500

#: A media type is stored and handed back as a response header; nothing here
#: parses it. Long enough for a real ``application/vnd.…`` carrying
#: parameters.
_MAX_MEDIA_TYPE = 255

_TOO_LONG = {
    _MAX_COMMENT_BODY: "comment_body_too_long",
    _MAX_ID: "id_too_long",
    _MAX_NAME: "name_too_long",
    _MAX_MEDIA_TYPE: "name_too_long",
}

#: A sanity bound on a number that is shown to a reporter and reserved
#: against, NOT a mirror of the sender's own fetch ceiling — that one is the
#: sender's to enforce and may change without this receiver hearing about it,
#: which is the cross-repo coupling `_MAX_COMMENT_BODY` deliberately accepts
#: and this one deliberately does not.
_MAX_ATTACHMENT_SIZE = 1024 * 1024 * 1024

#: How long the request-path fetch may run before it leaves the rest to the
#: worker. Comfortably more than one file on a healthy link, and far less than
#: a worker tick.
_REQUEST_FETCH_BUDGET_SECONDS = 60.0

_DEDUP_INDEX = "uq_issue_comments_external_id"


class _Invalid(Exception):
    """A payload this endpoint will not act on. Carries no caller data."""

    def __init__(self, message: str, code: str = "invalid_value") -> None:
        super().__init__(message)
        self.code = code


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"ok": False, "error": code, "message": message}, status_code=status)


class _TooLarge(Exception):
    """Body past the cap. Its own type so the handler can answer in this
    route's envelope — ``HTTPException`` would return FastAPI's ``detail``
    shape, and a caller parsing one error shape would find a different one
    for this single status."""


async def _read_bounded_body(request: Request) -> bytes:
    total = 0
    chunks: list[bytes] = []
    async for chunk in request.stream():
        total += len(chunk)
        if total > _MAX_BODY_BYTES:
            raise _TooLarge
        chunks.append(chunk)
    return b"".join(chunks)


def _bearer(request: Request) -> str:
    header = (request.headers.get("authorization") or "").strip()
    scheme, _, token = header.partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


def _authenticated(request: Request, secret: str) -> bool:
    """Constant-time comparison, on BYTES.

    ``hmac.compare_digest`` raises ``TypeError`` on a non-ASCII ``str``, and
    the header is fully caller-supplied — comparing the strings directly
    would turn any non-ASCII bearer into an unhandled 500, which is a
    different answer from 401 and therefore an oracle.
    """
    return hmac.compare_digest(_bearer(request).encode("utf-8"), secret.encode("utf-8"))


def _timestamp(value: Any, field: str) -> datetime:
    """Parse an ISO-8601 timestamp, and REFUSE one with no offset.

    The columns these land in are ``timestamptz``, so a naive value is
    resolved against whatever the session's timezone happens to be. For
    ``external_updated_at`` that is the ordering fence itself: the same
    instant sent naively by two senders, or by one sender either side of a
    timezone change, orders differently, and the losing snapshot applies
    stale tracker state (CWE-20).

    Refusing rather than assuming UTC, which is the opposite of what
    ``support_config.cutover_at()`` does, and deliberately: that value is
    typed by an operator who means local midnight, while this one is
    machine-generated by a sender that always emits an offset. A naive value
    here means the sender is wrong, and saying so beats guessing correctly
    most of the time.
    """
    if not isinstance(value, str):
        raise _Invalid(f"{field} must be an ISO-8601 timestamp", "invalid_timestamp")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise _Invalid(f"{field} must be an ISO-8601 timestamp", "invalid_timestamp") from exc
    if parsed.tzinfo is None or parsed.tzinfo.utcoffset(parsed) is None:
        raise _Invalid(f"{field} must carry a UTC offset (e.g. 2026-09-10T12:00:00+00:00)", "invalid_timestamp")
    return parsed


def _text(value: Any, field: str, *, required: bool = True, max_length: int) -> str | None:
    if value is None and not required:
        return None
    if not isinstance(value, str) or (required and not value.strip()):
        raise _Invalid(f"{field} must be a non-empty string" if required else f"{field} must be a string or null")
    # Blank-is-absent is decided BEFORE the length check, and the order is
    # the point. A whitespace-only optional value carries no content at any
    # length, so measuring it first rejects a snapshot over a field that
    # means nothing — and since the sender re-pushes every 400, it would
    # retry that snapshot for ever.
    #
    # Blank OPTIONAL means absent, not present-and-empty: storing `""` in
    # `external_key` would make the report look mirrored to `resolve()`'s
    # `external_key IS NULL` guard, which then refuses the local Resolve on
    # a report no tracker holds, naming the empty string as where to close
    # it instead.
    if not required and not value.strip():
        return None
    if len(value) > max_length:
        raise _Invalid(f"{field} must be at most {max_length} characters", _TOO_LONG.get(max_length, "invalid_value"))
    if storable_text(value) != value:
        raise _Invalid(f"{field} must be valid UTF-8 text with no NUL characters")
    return value


def _canonical_key(value: str | None) -> str | None:
    """The tracker's key, stored the way every surface hands it back.

    This is the only place the key ENTERS, and every surface that offers it
    to a reader trims what they give back: the drawer, `agnes issue show`,
    the `?report=` deep link, the MCP tools. Stored padded, the key shown and
    the key stored differ and nobody can act on what they see — the lookup's
    own `BTRIM` (`IssueReportsPgRepository.get`) is the belt to this brace.

    Deliberately NOT folded into `_text`: that is shared with the comment
    BODY, which is the tracker user's prose. Trimming an identifier is
    canonicalization; trimming prose is editing it, and this receiver has no
    business doing that silently. Blank is already `None` by the time it gets
    here (`_text`'s `required=False` branch), which must stay — `''` reads as
    externally managed to `resolve()`'s `external_key IS NULL` guard.
    """
    return value.strip() if value else None


def _size(value: Any, field: str) -> int:
    """A byte count, as an integer, bounded at both ends.

    ``bool`` is excluded explicitly because it is an ``int`` in Python, and a
    payload carrying ``true`` here is malformed rather than one byte long —
    the same trap ``_parse`` sidesteps on ``contract_version``.
    """
    if not isinstance(value, int) or isinstance(value, bool):
        raise _Invalid(f"{field} must be an integer number of bytes")
    if value < 0 or value > _MAX_ATTACHMENT_SIZE:
        raise _Invalid(f"{field} must be between 0 and {_MAX_ATTACHMENT_SIZE} bytes")
    return value


def _attachments(raw: Any) -> list[dict[str, Any]]:
    """The files one comment names. Refs only — the bytes are fetched later.

    Absent and empty are the same thing, deliberately: every comment written
    before this field existed carries no key, and a sender that has nothing
    to declare should not have to send an empty list to say so.

    Duplicate ids within one comment are refused rather than collapsed. They
    cannot come from a well-formed snapshot, the unique index would abort the
    whole transaction on the second one anyway, and answering 400 here says
    which payload was wrong instead of surfacing as a retryable-looking 409
    the sender would repeat for ever.
    """
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise _Invalid("comment attachments must be a list")
    if len(raw) > _MAX_ATTACHMENTS:
        raise _Invalid(f"a comment may carry at most {_MAX_ATTACHMENTS} attachments", "too_many_attachments")

    parsed: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise _Invalid("each attachment must be an object")
        # `_canonical_key` for the reason it exists: this is an identifier,
        # not prose. Stored padded it would pass here and then fail the
        # sender's own path check, so the file would be stamped permanently
        # and lost to a space, and the minted URL in the comment body could
        # never match it either.
        external_id = _canonical_key(_text(item.get("id"), "attachment id", max_length=_MAX_ID))
        # **Refused here rather than stored and stamped later.** Three layers
        # enforce this shape (the fetch will not build a path from it, the
        # serve route will not read one back), so a ref outside it is a row
        # whose only future is a `fetch_error` recording that validation was
        # skipped. Saying 400 tells the sender which payload was wrong, which
        # is what this receiver does with every other unusable value.
        if not external_id or not ATTACHMENT_ID_RE.match(external_id):
            raise _Invalid("attachment id must be 1-128 characters of A-Z, a-z, 0-9, _ or -")
        if external_id in seen:
            raise _Invalid("attachment ids must be unique within a comment")
        seen.add(external_id)
        parsed.append(
            {
                "external_attachment_id": external_id,
                "filename": _text(item.get("filename"), "attachment filename", max_length=_MAX_NAME),
                "media_type": _text(
                    item.get("media_type"),
                    "attachment media_type",
                    max_length=_MAX_MEDIA_TYPE,
                ),
                "size_bytes": _size(item.get("size"), "attachment size"),
            }
        )
    return parsed


def _removed_attachments(raw: Any) -> list[str]:
    """The tracker ids support removed from this ticket: a tombstone list.

    Absent and empty both mean none, the rule ``_attachments`` states for the
    same reason. An id this instance does not hold is NOT refused here or
    anywhere: the list is the ticket's whole history of removals and is
    re-sent on every push, so most ids are ones already applied, and some
    were never on this instance at all (a file support added and removed
    before anything synced it). A refusal would 400 every change in the push.

    **A malformed id is refused**, which is a different thing: it cannot have
    come from the tracker, and the grammar is the one the sender already
    enforces on ``comment.attachment_ids`` in the other direction. Strings
    only, as on the wire today — a number would mean the sender changed shape,
    and saying so beats guessing what it meant. Not trimmed either, unlike the
    inbound ref id: this is machine-emitted from a changelog, never typed.

    Duplicates collapse rather than refuse. Applying a removal twice is the
    same as applying it once, which is the property the whole key rests on.
    """
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise _Invalid("removed_attachments must be a list")
    if len(raw) > _MAX_REMOVED_ATTACHMENTS:
        raise _Invalid(
            f"removed_attachments may carry at most {_MAX_REMOVED_ATTACHMENTS} ids", "too_many_removed_attachments"
        )
    for item in raw:
        if not isinstance(item, str) or not TRACKER_ATTACHMENT_ID_RE.match(item):
            raise _Invalid("each removed_attachments id must be a string of 1-128 digits")
    return list(dict.fromkeys(raw))


def _comment(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise _Invalid("each comment must be an object")
    # `isinstance` first: a dict lookup on an unhashable value (a list, an
    # object) raises `TypeError`, which would answer a bare 500 to what is an
    # ordinary bad payload. The tuple membership test this replaced could not.
    wire_kind = raw.get("author_kind")
    kind = WIRE_AUTHOR_KINDS.get(wire_kind) if isinstance(wire_kind, str) else None
    # From the sender, but not unchecked: an unrecognised kind is refused
    # rather than defaulted. See the module docstring.
    if kind is None:
        raise _Invalid(f"comment author_kind must be one of {', '.join(WIRE_AUTHOR_KINDS)}", "invalid_author_kind")
    return {
        "id": _text(raw.get("id"), "comment id", max_length=_MAX_ID),
        "body": _text(raw.get("body"), "comment body", max_length=_MAX_COMMENT_BODY),
        "author_kind": kind,
        "author_display_name": _text(
            raw.get("author_display_name"),
            "comment author_display_name",
            required=False,
            max_length=_MAX_NAME,
        ),
        "created_at": _timestamp(raw.get("created_at"), "comment created_at"),
        "attachments": _attachments(raw.get("attachments")),
    }


_MAX_EMAIL = 254


def _participants(raw: Any) -> list[dict[str, Any]] | None:
    if raw is None:
        return None
    if not isinstance(raw, list):
        raise _Invalid("participants must be a list")
    people = []
    for item in raw:
        if not isinstance(item, dict):
            raise _Invalid("each participant must be an object")
        people.append(
            {
                "id": _text(item.get("id"), "participant id", max_length=_MAX_ID),
                "email": _text(item.get("email"), "participant email", required=False, max_length=_MAX_EMAIL),
                "display_name": _text(
                    item.get("display_name"), "participant display_name", required=False, max_length=_MAX_NAME
                ),
            }
        )
    return people


def _declined(raw: Any, status: str, external_key: str | None) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise _Invalid("declined must be an object or null")
    if status != "resolved":
        raise _Invalid("declined must come with status resolved")
    if external_key is None:
        raise _Invalid("declined must come with issue_key")
    return {
        "reason": _text(raw.get("reason"), "declined reason", required=False, max_length=_MAX_COMMENT_BODY),
        "by": _text(raw.get("by"), "declined by", max_length=_MAX_NAME),
        "at": _timestamp(raw.get("at"), "declined at"),
    }


def _change(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise _Invalid("each change must be an object")
    status = raw.get("status")
    if status not in ISSUE_STATUSES:
        raise _Invalid(f"status must be one of {', '.join(ISSUE_STATUSES)}", "invalid_status")
    comments = raw.get("comments", [])
    if not isinstance(comments, list):
        raise _Invalid("comments must be a list")
    replies_closed = raw.get("replies_closed", False)
    if not isinstance(replies_closed, bool):
        raise _Invalid("replies_closed must be a boolean")
    external_key = _canonical_key(_text(raw.get("issue_key"), "issue_key", required=False, max_length=_MAX_ID))
    resolver = raw.get("resolved_by") if status == "resolved" else None
    return {
        "issue_id": _text(raw.get("issue_id"), "issue_id", max_length=_MAX_ID),
        "external_key": external_key,
        "status": status,
        "external_category": _text(raw.get("category"), "category", required=False, max_length=_MAX_NAME),
        "external_updated_at": _timestamp(raw.get("updated_at"), "updated_at"),
        "external_replies_closed": replies_closed,
        "comments": [_comment(c) for c in comments],
        "removed_attachments": _removed_attachments(raw.get("removed_attachments")),
        "declined": _declined(raw.get("declined"), status, external_key),
        "participants": _participants(raw.get("participants")),
        "resolved_by": _text(
            resolver.strip() if isinstance(resolver, str) else resolver,
            "resolved_by",
            required=False,
            max_length=_MAX_NAME,
        ),
    }


def _echoed(value: Any) -> str | None:
    if not isinstance(value, str) or len(value) > _MAX_ID or storable_text(value) != value:
        return None
    return value


def _rejection(index: int, raw: Any, exc: _Invalid) -> dict[str, Any]:
    fields = raw if isinstance(raw, dict) else {}
    return {
        "index": index,
        "issue_id": _echoed(fields.get("issue_id")),
        "issue_key": _echoed(fields.get("issue_key")),
        "error": exc.code,
        "message": str(exc),
    }


def _load(body: bytes) -> Any:
    try:
        return json.loads(body)
    except (ValueError, UnicodeDecodeError) as exc:
        raise _Invalid("body must be JSON") from exc


def _parse(payload: Any) -> tuple[list[tuple[int, dict[str, Any]]], list[dict[str, Any]], bool]:
    if not isinstance(payload, dict):
        raise _Invalid("body must be a JSON object")
    version = payload.get("contract_version")
    # A MISSING or non-integer version is a malformed envelope, not a sender
    # speaking a newer contract — those are different problems and the
    # operator reading the log should not have to guess which one happened.
    if not isinstance(version, int) or isinstance(version, bool):
        raise _Invalid("contract_version must be an integer")
    if version != CONTRACT_VERSION:
        raise _Invalid("unsupported_version", "unsupported_version")
    changes = payload.get("changes")
    if not isinstance(changes, list):
        raise _Invalid("changes must be a list")
    per_change = payload.get("per_change_results", False)
    if not isinstance(per_change, bool):
        raise _Invalid("per_change_results must be a boolean")
    valid: list[tuple[int, dict[str, Any]]] = []
    rejected: list[dict[str, Any]] = []
    for index, raw in enumerate(changes):
        try:
            valid.append((index, _change(raw)))
        except _Invalid as exc:
            if not per_change:
                raise
            rejected.append(_rejection(index, raw, exc))
    return valid, rejected, per_change


@dataclass
class AppliedChanges:
    status: int
    body: dict[str, Any]
    followups: list[Callable[[], Any]] = field(default_factory=list)
    applied: list[dict[str, Any]] = field(default_factory=list)


@router.post("/api/support/changes")
async def receive_support_changes(request: Request, background: BackgroundTasks) -> JSONResponse:
    """Apply a batch of external-tracker changes; 200 only once durable."""
    secret = support_config.push_secret()
    if not secret:
        # Fail closed BEFORE looking at the request at all, so an instance
        # with the feature off never compares anything against an empty
        # secret (which an empty bearer token would match).
        logger.warning("AGNES_SUPPORT_PUSH_SECRET is not set — refusing support change push")
        return _error(503, "not_configured", "This instance does not accept support changes.")

    # Authenticate on the HEADERS, before a single byte of the body is read.
    # The bearer token is all `_authenticated` needs, so buffering first only
    # let an unauthenticated caller make this process hold up to 5 MiB per
    # request, as often as it liked (CWE-400). Rejecting first costs an
    # attacker the whole body and costs us nothing.
    if not _authenticated(request, secret):
        logger.warning("support change push rejected: bad push secret")
        return _error(401, "unauthorized", "Invalid push secret.")

    try:
        body = await _read_bounded_body(request)
    except _TooLarge:
        return _error(413, "payload_too_large", f"Body must be under {_MAX_BODY_BYTES // (1024 * 1024)} MiB.")

    try:
        payload = _load(body)
    except _Invalid as exc:
        return _error(400, "invalid_payload", str(exc))

    outcome = await run_in_threadpool(apply_support_changes, payload)
    for task in outcome.followups:
        background.add_task(task)
    return JSONResponse(outcome.body, status_code=outcome.status)


def apply_support_changes(payload: Any, *, fetch_attachments: bool = True) -> AppliedChanges:
    try:
        changes, rejected, per_change = _parse(payload)
    except _Invalid as exc:
        code = "unsupported_version" if exc.code == "unsupported_version" else "invalid_payload"
        return AppliedChanges(400, {"ok": False, "error": code, "message": str(exc)})

    from app.services.issue_reply_notify import notify_report_updates, record_report_update
    from src.issue_triage import decline_plan, decline_responder
    from src.repositories import issue_reports_repo

    repo = issue_reports_repo()
    applied = stale = unknown = conflicts = comments_added = attachments_added = attachments_removed = declined = 0
    report_updates: dict[str, dict[str, Any]] = {}
    ignored: list[dict[str, Any]] = []
    skipped_participants: list[dict[str, Any]] = []
    joined: list[tuple[str, str]] = []
    applied_changes: list[dict[str, Any]] = []
    responder = decline_responder() if any(change["declined"] for _, change in changes) else None
    for index, change in changes:
        try:
            declined_change = change.pop("declined")
            decline = decline_plan(declined_change, responder) if declined_change and responder else None
            result = repo.apply_external_change(**change, decline=decline)
        except IntegrityError as exc:
            # ONLY the deduplication index is a conflict worth retrying. Any
            # other constraint failure is a defect in the payload or the
            # schema, and answering `apply_conflict` to it would put the
            # sender in a retry loop that can never succeed, behind an error
            # code describing something that did not happen. Re-raised so it
            # surfaces as a real 500 with a stack trace somebody can read.
            if _DEDUP_INDEX not in str(getattr(exc, "orig", exc)):
                raise
            # Caught per change rather than left to propagate, for three
            # reasons: an unhandled error would answer a bare 500 that is
            # indistinguishable from a crash, it would abandon every later
            # change in the batch, and it would skip the audit row below.
            # The batch continues and the response is non-2xx, so the
            # sender re-pushes; by then the losing comment is present and
            # the deduplication read sees it.
            logger.warning("support change for %s lost a concurrent insert; will be re-pushed", change["issue_id"])
            conflicts += 1
            continue
        attachments_removed += result["attachments_removed"]
        for user_id in result.get("participants_added") or ():
            joined.append((change["issue_id"], user_id))
        if change["participants"]:
            skipped = result.get("skipped_participants")
            if skipped is None:
                strangers = set(repo.tracker_participants_not_users(change["participants"]))
                skipped = [
                    {"email": person["email"], "reason": "not_a_user"}
                    for person in change["participants"]
                    if person["email"] and person["email"].lower() in strangers
                ]
            skipped_participants.extend({"index": index, **entry} for entry in skipped)
        if result["applied"]:
            applied += 1
            declined += result["declined"]
            comments_added += result["comments_added"]
            attachments_added += result["attachments_added"]
            record_report_update(report_updates, change["issue_id"], result)
            applied_changes.append(
                {
                    "issue_id": change["issue_id"],
                    "issue_key": change["external_key"],
                    "updated_at": change["external_updated_at"],
                }
            )
        elif result["reason"] == "unknown_issue":
            unknown += 1
        else:
            stale += 1
            if result["reason"] in IGNORED_CHANGE_REASONS:
                ignored.append(
                    {
                        "index": index,
                        "issue_id": change["issue_id"],
                        "issue_key": change["external_key"],
                        "reason": result["reason"],
                        "linked_key": result["linked_key"],
                    }
                )

    if applied:
        from app.services.admin_queue_notify import request_linked_report_refresh

        request_linked_report_refresh()
    if rejected:
        logger.warning(
            "support change push: %d change(s) rejected: %s",
            len(rejected),
            ", ".join(f"#{r['index']}={r['error']}" for r in rejected),
        )

    if unknown:
        # Worth a line: it means the tracker holds an item for a report this
        # instance no longer has, which nothing else will ever surface.
        logger.info("support change push referenced %d issue(s) this instance does not have", unknown)

    from src.audit_helpers import log_safe

    log_safe(
        user_id=None,
        action="issue.external_changes_applied",
        resource="support/changes",
        params={
            "applied": applied,
            "stale": stale,
            "unknown": unknown,
            "conflicts": conflicts,
            "comments_added": comments_added,
            "attachments_added": attachments_added,
            "attachments_removed": attachments_removed,
            "rejected": len(rejected),
            "ignored": len(ignored),
            "declined": declined,
        },
    )

    followups: list[Callable[[], Any]] = []
    if report_updates:
        followups.append(partial(notify_report_updates, report_updates))
    if joined:
        from app.services.issue_reply_notify import notify_participants_joined

        followups.append(partial(notify_participants_joined, joined))

    if attachments_added and fetch_attachments:
        # **After the response, never inside it.** The push is 200 once the
        # refs are durable; the bytes are a second, slower conversation with
        # the tracker, and making the sender wait for it would put a file
        # download inside a request whose timeout the sender chose for a JSON
        # write. The refs are already stored, so if this task never runs — a
        # restart, an instance that cannot reach the tracker outbound — the
        # ``support-sync`` worker fetches them on its next tick and the only
        # cost is the delay.
        #
        # Bounded by `fetch_pending_attachments`'s own batch: this is a
        # synchronous callable, so Starlette runs it in the bounded anyio
        # worker pool, and an unbounded drain here would hold a request
        # thread for as long as the tracker took to hand over every file.
        import time

        from app.services.support_sender import fetch_pending_attachments

        # **Bounded in TIME as well as in count.** This runs on the bounded
        # anyio worker pool, shared with every synchronous route handler and
        # every blocking auth dependency, and a batch of ten against a slow
        # tracker would hold one of those threads for minutes. A short budget
        # takes the files this push is most likely waiting on and leaves the
        # rest to the worker, which exists for exactly that.
        followups.append(
            partial(
                fetch_pending_attachments,
                limit=min(attachments_added, 3),
                deadline=time.monotonic() + _REQUEST_FETCH_BUDGET_SECONDS,
                first_row_always=False,
            )
        )
    summary: dict[str, Any] = {
        "ok": not conflicts and not rejected,
        "applied": applied,
        "stale": stale,
        "unknown": unknown,
        "conflicts": conflicts,
        "comments_added": comments_added,
        "attachments_added": attachments_added,
        "attachments_removed": attachments_removed,
    }
    if skipped_participants:
        summary["skipped_participants"] = skipped_participants
    if per_change:
        summary["rejected"] = len(rejected)
        summary["rejected_changes"] = rejected
        summary["ignored_changes"] = ignored
    if conflicts:
        # Non-2xx on purpose, and the counts still ride along so an operator
        # reading the sender's log can see what DID land. A 200 here would
        # tell the sender everything arrived and it would never re-push the
        # changes this batch lost — the one failure mode this endpoint is
        # built to avoid.
        summary["error"] = "apply_conflict"
        return AppliedChanges(409, summary, followups, applied_changes)
    return AppliedChanges(200, summary, followups, applied_changes)
