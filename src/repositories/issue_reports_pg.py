"""Postgres repository for ``issue_reports`` / ``issue_comments``.

PG-ONLY (A3 PG-first ratchet). No DuckDB sibling; registered ``PG``-only in
:data:`src.repositories._REGISTRY`; resolving it on a DuckDB-backed instance
raises :class:`src.repositories.RequiresPostgresBackend` (a typed ``501`` at
the API). ``created_by`` is the USER ID, which is what the internal-table
row filter compares against.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from itertools import takewhile
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.issue_answer_hold import (
    ACTIVE_STATES,
    EFFECT_NONE,
    EFFECT_REOPENED,
    EFFECT_RESOLVED,
    EFFECT_ROUTED,
    OUTCOME_ESCALATED,
    OUTCOME_NO_REPLY,
    OUTCOME_PARTICIPANT_ASKED,
    OUTCOME_REOPENED,
    OUTCOME_REPORTER_ASKED,
    OUTCOME_REPORTER_REPLIED,
    OUTCOME_REPORTER_RESOLVED,
    OUTCOME_STAFF,
    OUTCOME_TIMED_OUT,
    REPLY_NOTE,
    REPLY_RULE_STATES,
    SILENCE_NOTE,
    VERDICT_ESCALATE,
    VERDICT_NONE,
    VERDICT_RESOLVED,
    VERDICT_SOLVED,
    resolve_after,
)
from src.issue_duplicates import (
    MOVE_DUPLICATE,
    MOVE_DUPLICATE_RECEIVED,
    REFUSED_HAS_DUPLICATES,
    REFUSED_ORIGINAL_IS_DUPLICATE,
    REFUSED_ORIGINAL_RESOLVED,
    REFUSED_SAME_REPORT,
    SKIPPED_LIMIT,
    SKIPPED_NO_ACCESS,
    DuplicateRefused,
    LeftOut,
    MarkedDuplicate,
    resolution_note,
)
from src.issue_participants import (
    EVENT_ADDED,
    EVENT_LEFT,
    EVENT_NOT_ON_TICKET,
    EVENT_REMOVED,
    EVENT_SKIPPED,
    MAX_PARTICIPANTS,
    may_see,
)
from src.issue_responders import ResponderScope
from src.issue_triage import (
    MOVE_ANSWER_ROUTED,
    MOVE_ANSWER_SOLVED,
    MOVE_AWAIT_REPORTER,
    MOVE_AWAIT_UNDONE,
    MOVE_DECLINE,
    MOVE_REPORTER_REPLIED,
    MOVE_RESOLVE,
    MOVE_SUPPORT_FOLLOW_UP,
    MOVE_SUPPORT_REOPEN,
    MOVE_SUPPORT_RESOLVE,
    MOVE_WITHDRAW,
    PASSED_ON_MOVES,
    RECEIVED_MOVES,
    REFUSED_CHANGED,
    REFUSED_NOT_TRIAGED,
    REFUSED_RELINK_PENDING,
    REFUSED_RESOLVED,
    REFUSED_WITHDRAW,
    RESOLVED_MOVES,
    Decline,
    Responder,
)
from src.models.issue_reports import (
    ATTACHMENT_ID_RE,
    ISSUE_STATUS_ACTIVE,
    ISSUE_STATUSES,
    OUTBOUND_AUTHOR_KINDS_SQL,
    WIRE_UPLOAD_MAX_BYTES,
)
from src.repositories.issue_triage_pg import (
    ANSWER_HELD_SQL,
    AUTOMATED_COMMENT_SQL,
    KEY_NOT_RELEASED_SQL,
    NOT_HELD_FROM_TRACKER_SQL,
    RESOLVE_DUE_SQL,
    RESOLVED_SET_SQL,
    TRACKER_HOLDS_SQL,
    end_hold,
    insert_move,
    lock_triage,
    record_decline,
    record_status_move,
    release_for_withdraw,
    resolve_held,
    responder_scope_sql,
    set_responder,
    tracker_triage,
    write_initial_triage,
)
from src.term_search import term_matches

logger = logging.getLogger(__name__)


_REPORTER_NAMES = (
    "(SELECT u.name FROM users u WHERE u.id = r.created_by)",
    "(SELECT string_agg(p.display_name, ' ') FROM issue_connector_links l"
    " JOIN issue_connector_people p ON p.connector_id = l.connector_id"
    " AND p.external_user_id = l.reporter_external_user_id"
    " WHERE l.issue_id = r.id AND l.role IN ('origin', 'mirror'))",
)
_OWN_REPORT_FIELDS = ("r.title", "r.body")
_QUEUE_FIELDS = (*_OWN_REPORT_FIELDS, "r.created_by_email", *_REPORTER_NAMES)
_SHARED_FIELDS = (*_OWN_REPORT_FIELDS, "r.created_by_email")


def _with_search(
    where: str, params: dict[str, Any], q: str | None, fields: Sequence[str], *, prefix: str = "q"
) -> tuple[str, dict[str, Any]]:
    for i, (term, match, bound) in enumerate(term_matches(fields, q, prefix=prefix)):
        params = {**params, **bound}
        number = _NUMBER_RE.match(term)
        if number:
            where += f" AND ({match} OR r.number = :{prefix}_number{i})"
            params[f"{prefix}_number{i}"] = int(number.group(1))
        else:
            where += f" AND {match}"
    return where, params


_HISTORY_FROM = "FROM issue_responder_moves m JOIN issue_reports r ON r.id = m.issue_id"


class UnknownHistoryCursor(LookupError):
    pass


#: Whether an upload may already be on the tracker. Not only "it has an id":
#: a send that timed out counts as a transient failure and leaves the id NULL,
#: yet the tracker may have stored the file before the answer was lost. So
#: once a request has been attempted the file is treated as sent — the
#: uploader's delete is refused and the page offers none. ``send_attempted_at``
#: is the durable half: stamped before the request leaves, it survives an
#: answer that was lost and a process that died, which record neither of the
#: other two.
_UPLOAD_MAY_HAVE_CROSSED_SQL = (
    "(external_attachment_id IS NOT NULL OR attempts > 0 OR send_attempted_at IS NOT NULL OR link_sent_at IS NOT NULL)"
)

_NUMBER_RE = re.compile(r"^#?(\d{1,9})$")

_ROW_SELECT = """
    SELECT r.*,
           (SELECT COUNT(*) FROM issue_comments c WHERE c.issue_id = r.id) AS comment_count
    FROM issue_reports r
"""


def unlink_removed_files(issue_id: str, files: Sequence[tuple[str, str]], *, strict: bool = False) -> None:
    """Take a removed file's bytes off disk, inside the directory it lives in.

    ``files`` is ``(table, name)``: an inbound file is named by the tracker's
    id under ``attachment_dir``, an upload by its own row id under
    ``upload_dir``. The directory helpers are ``app/api/issues.py``'s, which
    own the layout and its containment (the same reason the sender imports
    them rather than rebuilding the path); the name is re-validated against
    ``ATTACHMENT_ID_RE`` here, where it is appended to a directory, as every
    other reader of these files does.

    **Best effort, and loud**, for a tombstone: the rows are committed as
    removed, so every serve route answers 404 whatever happens here, and the
    next push names the id again and retries (``_apply_removals`` returns
    every removed row it names, not only the new ones). ``strict`` re-raises
    instead, for a caller with no later event to retry on — the uploader's
    own delete, which rolls back and lets the uploader try again.
    """
    if not files:
        return
    from app.api.issues import attachment_dir, upload_dir

    directory = {"issue_comment_attachments": attachment_dir, "issue_comment_uploads": upload_dir}
    for table, name in files:
        if not ATTACHMENT_ID_RE.match(name):
            continue
        try:
            (directory[table](issue_id) / name).unlink(missing_ok=True)
        except OSError:
            if strict:
                raise
            logger.warning(
                "removed file %s on %s could not be unlinked; the next push retries", name, issue_id, exc_info=True
            )


class IssueAlreadyResolved(Exception):
    """``resolve()`` on a row that is already ``resolved`` — the first
    resolver's signature must not be overwritten."""


def takes_replies(*, closed: bool, external_key: str | None, follow_up: bool) -> bool:
    return not closed or (follow_up and bool(external_key))


class IssueRepliesClosed(Exception):
    pass


class IssueChangedMeanwhile(Exception):
    pass


class UploadFenced(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class IssueExternallyManaged(Exception):
    """``resolve()`` on a report an external tracker owns.

    Carries the external key, because the only useful thing to tell the
    admin is where to go and close it instead. Raised from inside the
    guarded UPDATE's follow-up read rather than decided by the caller, so
    the check cannot be outrun by an outbound filing that lands between.
    """

    def __init__(self, external_key: str):
        super().__init__(external_key)
        self.external_key = external_key


class IssueStatusNotMovable(Exception):
    def __init__(self, issue_id: str, *, status: str):
        super().__init__(issue_id)
        self.status = status


class IssueNotExternallyManaged(Exception):
    """``clear_external_link()`` on a report no external tracker holds.

    Not a silent success: a no-op 200 would put an audit row on the record
    describing an unlink that released nothing, and two admins racing on one
    stuck report would both be told they fixed it.

    Carries the report's ``status``, read inside the same locked transaction
    that decided the refusal — the same reason
    :class:`IssueExternallyManaged` carries the key rather than letting the
    caller look it up. The caller's answer depends on the status (a report
    already resolved must not be pointed at Resolve), and a status the
    caller reads for itself afterwards can be overtaken by a concurrent
    ``resolve()`` in EITHER direction, so re-reading narrows that window
    without closing it. Reading it under the row lock leaves only the
    irreducible part: the admin reads the message a moment later regardless.
    """

    def __init__(self, issue_id: str, *, status: str):
        super().__init__(issue_id)
        self.status = status


def _with_status(where: str, params: dict[str, Any], status: str | Sequence[str] | None) -> tuple[str, dict[str, Any]]:
    """Narrow a list/count WHERE on one status filter token.

    Shared by ``_list`` and ``_count`` because they answer the same question
    and must answer it identically: the envelope pairs the rows with the
    count, so a clause that drifted between the two would report a total the
    list cannot contain and mis-set ``truncated``. Both alias the table ``r``
    so this is one string rather than two that have to agree.

    ``ISSUE_STATUS_ACTIVE`` is not a stored value. It means "not resolved", so
    it covers ``awaiting_customer`` as well as ``open``: the Open tab and every
    CLI default send it, and with exact equality a report the tracker parked on
    the reporter would otherwise vanish from the view that reporter looks at.
    ``None`` is no filter at all, which is what ``all`` resolves to upstream.
    """
    if not status:
        return where, params
    if status == ISSUE_STATUS_ACTIVE:
        return f"{where} AND r.status <> 'resolved'", params
    if not isinstance(status, str):
        return f"{where} AND r.status = ANY(:statuses)", {**params, "statuses": list(status)}
    return f"{where} AND r.status = :status", {**params, "status": status}


class IssueParticipantsFull(Exception):
    def __init__(self, cap: int):
        super().__init__(cap)
        self.cap = cap


class IssueParticipantIsReporter(Exception):
    pass


_ORIGINAL_OF_SQL = "FROM issue_duplicates d JOIN issue_reports o ON o.id = d.original_id WHERE d.issue_id = "


class IssueMarkedDuplicate(IssueRepliesClosed):
    def __init__(self, original_number: int):
        super().__init__(original_number)
        self.original_number = original_number


def _without_surface(
    where: str, params: dict[str, Any], surface: str | None, pages: str | None = None
) -> tuple[str, dict[str, Any]]:
    if pages is not None:
        where = f"{where} AND NOT COALESCE({pages}, FALSE)"
    if surface is None:
        return where, params
    return f"{where} AND r.source_surface <> :excluded_surface", {**params, "excluded_surface": surface}


_SHARED_WITH = "r.id IN (SELECT p.issue_id FROM issue_participants p WHERE p.user_id = :uid)"

QUEUE_ORDERS = {
    "activity": "r.last_activity_at DESC, r.number DESC",
    "created": "r.created_at DESC, r.number DESC",
}
QUEUE_CREATED_DAYS = {"7d": 7, "30d": 30, "90d": 90, "365d": 365}
WAITING_TEAM = "~triage"
NO_TEAM = "~none"
NO_CATEGORY = "~none"
_CATEGORY_SQL = "COALESCE(r.external_category, :category_none)"
_REPORTER_FACET_LIMIT = 100
_TEAM_SQL = (
    "COALESCE((SELECT CASE WHEN t.state = 'waiting' AND r.status = 'resolved' THEN :team_none "
    "WHEN t.state = 'waiting' THEN :team_waiting "
    "WHEN t.responder_id = ANY(:team_live) THEN t.responder_id ELSE :team_default END "
    "FROM issue_triage t WHERE t.issue_id = r.id), :team_none)"
)


@dataclass(frozen=True)
class QueueTeams:
    live: tuple[str, ...]
    default: str

    def params(self) -> dict[str, Any]:
        return {
            "team_waiting": WAITING_TEAM,
            "team_none": NO_TEAM,
            "team_live": list(self.live),
            "team_default": self.default,
        }


@dataclass(frozen=True)
class QueueFilters:
    teams: tuple[str, ...] = ()
    categories: tuple[str, ...] = ()
    reporters: tuple[str, ...] = ()
    parked: bool = False
    created: str | None = None
    order: str = "activity"
    team_map: QueueTeams | None = None


def _with_filters(
    where: str, params: dict[str, Any], filters: QueueFilters | None, *, skip: str | None = None
) -> tuple[str, dict[str, Any]]:
    if filters is None:
        return where, params
    params = dict(params)
    if filters.teams and filters.team_map is not None and skip != "team":
        where += f" AND {_TEAM_SQL} = ANY(:teams)"
        params.update(filters.team_map.params(), teams=list(filters.teams))
    if filters.categories and skip != "category":
        where += f" AND {_CATEGORY_SQL} = ANY(:categories)"
        params.update(categories=list(filters.categories), category_none=NO_CATEGORY)
    if filters.reporters and skip != "reporter":
        where += " AND r.created_by = ANY(:reporters)"
        params["reporters"] = list(filters.reporters)
    if filters.parked and skip != "parked":
        where += " AND r.external_error IS NOT NULL"
    if filters.created and skip != "created":
        where += " AND r.created_at >= current_timestamp - make_interval(days => :created_days)"
        params["created_days"] = QUEUE_CREATED_DAYS[filters.created]
    return where, params


def _mine_where(user_id: str, q: str | None) -> tuple[str, dict[str, Any]]:
    return _with_search("r.created_by = :uid", {"uid": user_id}, q, _OWN_REPORT_FIELDS)


def _all_where(exclude_surface: str | None, exclude_pages: str | None, q: str | None) -> tuple[str, dict[str, Any]]:
    return _with_search(*_without_surface("TRUE", {}, exclude_surface, exclude_pages), q, _QUEUE_FIELDS)


def _responders_where(
    scope: ResponderScope, exclude_surface: str | None, exclude_pages: str | None, q: str | None
) -> tuple[str, dict[str, Any]]:
    return _with_search(
        *_without_surface(*responder_scope_sql(scope), exclude_surface, exclude_pages), q, _QUEUE_FIELDS
    )


def _shared_where(
    user_id: str, exclude_surface: str | None, exclude_pages: str | None, q: str | None
) -> tuple[str, dict[str, Any]]:
    return _with_search(
        *_without_surface(_SHARED_WITH, {"uid": user_id}, exclude_surface, exclude_pages), q, _SHARED_FIELDS
    )


def _row(mapping: Any) -> dict[str, Any]:
    d = dict(mapping)
    tracker_resolver = d.pop("external_resolved_by", None)
    if d.get("resolved_by") is None:
        d["resolved_by"] = tracker_resolver
    ctx = d.get("context_json")
    if isinstance(ctx, str):
        d["context_json"] = json.loads(ctx)
    return d


class AnswerRefused(Exception):
    def __init__(self, code: str, outcome: str | None = None) -> None:
        super().__init__(code)
        self.code, self.outcome = code, outcome


class VerdictNotExpected(Exception):
    pass


class FollowupIdTaken(Exception):
    pass


def _reply_hold_state(conn: Connection, issue_id: str) -> str | None:
    hold = conn.execute(sa.text("SELECT state FROM issue_answer_holds WHERE issue_id = :id"), {"id": issue_id}).first()
    if hold is None or hold[0] not in ("answering", *REPLY_RULE_STATES):
        return None
    lock_triage(conn, issue_id)
    row = conn.execute(
        sa.text(
            "SELECT h.state, (h.state <> 'resolved' OR (r.status = 'resolved' AND r.resolved_at <= h.ended_at)) "
            "FROM issue_answer_holds h JOIN issue_reports r ON r.id = h.issue_id "
            "WHERE h.issue_id = :id FOR UPDATE OF h"
        ),
        {"id": issue_id},
    ).first()
    return str(row[0]) if row is not None and row[1] else None


def _back_to_open(conn: Connection, issue_id: str) -> bool:
    return bool(
        conn.execute(
            sa.text(
                "UPDATE issue_reports r SET status = 'open', updated_at = current_timestamp, "
                "last_activity_at = current_timestamp "
                f"WHERE r.id = :id AND r.status = 'awaiting_customer' AND NOT {TRACKER_HOLDS_SQL}"
            ),
            {"id": issue_id, "bound_after": None},
        ).rowcount
    )


def _ask_for_person(conn: Connection, issue_id: str, *, outcome: str) -> bool:
    moved = _back_to_open(conn, issue_id)
    end_hold(conn, issue_id, outcome=outcome, route=True)
    return moved


def _asked_outcome(*, by_reporter: bool) -> str:
    return OUTCOME_REPORTER_ASKED if by_reporter else OUTCOME_PARTICIPANT_ASKED


def _apply_reply_rule(
    conn: Connection,
    issue_id: str,
    state: str,
    *,
    verdict: str | None,
    thanks: bool,
    author_id: str | None,
    by_reporter: bool,
) -> str:
    if state == "solved":
        if verdict == VERDICT_NONE:
            return EFFECT_NONE
        if verdict == VERDICT_ESCALATE:
            _ask_for_person(conn, issue_id, outcome=_asked_outcome(by_reporter=by_reporter))
            return EFFECT_ROUTED
        if verdict == VERDICT_RESOLVED or (verdict is None and thanks):
            resolved = resolve_held(conn, issue_id, outcome=OUTCOME_REPORTER_RESOLVED, note=REPLY_NOTE)
            return EFFECT_RESOLVED if resolved else EFFECT_NONE
        record_status_move(conn, issue_id, move=MOVE_REPORTER_REPLIED, actor_id=author_id)
        _ask_for_person(conn, issue_id, outcome=OUTCOME_REPORTER_REPLIED)
        return EFFECT_ROUTED
    if verdict in (VERDICT_RESOLVED, VERDICT_NONE):
        return EFFECT_NONE
    reopened = conn.execute(
        sa.text(
            "UPDATE issue_reports SET status = 'open', resolved_at = NULL, resolved_by = NULL, "
            "external_resolved_by = NULL, resolution_note = NULL, updated_at = current_timestamp, "
            "last_activity_at = current_timestamp WHERE id = :id AND status = 'resolved'"
        ),
        {"id": issue_id},
    ).rowcount
    if not reopened:
        return EFFECT_NONE
    record_status_move(conn, issue_id, move=MOVE_REPORTER_REPLIED, actor_id=author_id)
    end_hold(conn, issue_id, outcome=OUTCOME_REOPENED, route=True, states=("resolved",))
    return EFFECT_REOPENED


def _insert_comment(conn: Connection, values: dict[str, Any]) -> None:
    conn.execute(
        sa.text(
            """
            INSERT INTO issue_comments (id, issue_id, issue_owner_id, author_id, author_email, author_kind,
                                        author_team, author_display_name, body, attachments_expected,
                                        automated, created_at)
            VALUES (:id, :issue_id, :owner, :author_id, :author_email, :author_kind, :author_team,
                    :author_display_name, :body, :attachments_expected, :automated, clock_timestamp())
            """
        ),
        {"automated": False, **values},
    )


def _same_answer(
    conn: Connection,
    hold: Any,
    *,
    connector_id: str,
    verdict: str,
    body: str | None,
    message_id: str | None,
) -> bool:
    if hold["answer_comment_id"] is None:
        return body is None and hold["verdict"] == verdict
    return message_id is not None and (
        conn.execute(
            sa.text(
                "SELECT 1 FROM issue_connector_messages WHERE connector_id = :c AND external_message_id = :m "
                "AND comment_id = :k"
            ),
            {"c": connector_id, "m": message_id, "k": hold["answer_comment_id"]},
        ).first()
        is not None
    )


def _answer_routed_to(conn: Connection, issue_id: str, verdict: str, answered_at: Any) -> tuple[str, str] | None:
    if verdict == VERDICT_SOLVED:
        return None
    row = conn.execute(
        sa.text(
            "SELECT to_responder_id, to_responder_kind FROM issue_responder_moves "
            "WHERE issue_id = :id AND move = :move AND created_at >= :at ORDER BY created_at, id LIMIT 1"
        ),
        {"id": issue_id, "move": MOVE_ANSWER_ROUTED, "at": answered_at},
    ).first()
    return None if row is None else (row[0], row[1])


def _touch_activity(conn: Connection, issue_id: str) -> None:
    conn.execute(
        sa.text(
            "UPDATE issue_reports SET last_activity_at = current_timestamp, updated_at = current_timestamp WHERE id = :id"
        ),
        {"id": issue_id},
    )


def _insert_automated_comment(
    conn: Connection,
    issue_id: str,
    *,
    owner: str,
    connector_id: str,
    connector_name: str,
    author_id: str,
    body: str,
    message_id: str,
) -> str:
    from src.repositories import issue_connectors_repo

    comment_id = f"isc_{uuid4().hex[:16]}"
    _insert_comment(
        conn,
        {
            "id": comment_id,
            "issue_id": issue_id,
            "owner": owner,
            "author_id": author_id,
            "author_email": None,
            "author_kind": "admin",
            "author_team": None,
            "author_display_name": connector_name,
            "body": body,
            "attachments_expected": 0,
            "automated": True,
        },
    )
    issue_connectors_repo().insert_inbound_message(
        conn, connector_id=connector_id, message_id=message_id, issue_id=issue_id, comment_id=comment_id
    )
    _touch_activity(conn, issue_id)
    return comment_id


def _followup_replay(
    conn: Connection, *, connector_id: str, message_id: str, issue_id: str, body: str, answer_comment_id: str | None
) -> str | None:
    known = (
        conn.execute(
            sa.text(
                "SELECT m.issue_id, m.comment_id, m.direction, c.body, c.automated FROM issue_connector_messages m "
                "LEFT JOIN issue_comments c ON c.id = m.comment_id "
                "WHERE m.connector_id = :c AND m.external_message_id = :m"
            ),
            {"c": connector_id, "m": message_id},
        )
        .mappings()
        .first()
    )
    if known is None:
        return None
    if (
        known["issue_id"] == issue_id
        and known["direction"] == "in"
        and known["comment_id"] not in (None, answer_comment_id)
        and known["automated"]
        and known["body"] == body
    ):
        return str(known["comment_id"])
    raise FollowupIdTaken(message_id)


def _screenshot_refusal(conn: Connection, issue_id: str, within_seconds: float, *, lock: bool) -> str | None:
    row = (
        conn.execute(
            sa.text(
                "SELECT screenshot_expected, screenshot_path, external_key, "
                "created_at > current_timestamp - make_interval(secs => :within) AS in_time "
                f"FROM issue_reports WHERE id = :id{' FOR UPDATE' if lock else ''}"
            ),
            {"id": issue_id, "within": within_seconds},
        )
        .mappings()
        .first()
    )
    if row is None:
        return "missing"
    if not row["screenshot_expected"]:
        return "not_expected"
    if row["screenshot_path"]:
        return "taken"
    if row["external_key"]:
        return "sent"
    if not row["in_time"]:
        return "late"
    return None


class IssueReportsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    # -- reads ---------------------------------------------------------
    def get(self, issue_ref: str) -> dict[str, Any] | None:
        """Resolve one report from any identifier a person can be holding.

        Three forms, and this is the ONLY place any of them is resolved, so
        ``agnes issue show``, the MCP ``get_issue`` tool, the REST route and
        the web deep link all answer the same question the same way. A
        resolver that varied by caller is the thing to avoid: it would make
        "which ids work" a property of the surface you happened to use.

        * ``42`` / ``#42`` — the local number.
        * ``iss_…`` — the row id, exact.
        * ``TEAG-123`` — the support tracker's key (``external_key``), added
          once the list and the drawer started SHOWING that key as the
          report's identifier: the identifier on screen has to be the
          identifier a link takes, or the first thing a reader copies fails.
          Nothing enforces uniqueness on it (the namespace is the tracker's),
          so a key matching more than one report resolves to NOTHING rather
          than to a guess — see the ambiguity branch below.

        **This resolves; it does not authorize.** Every user-facing caller
        checks ownership on the row that comes back
        (``app/api/issues.py::_owned_or_admin``) or is admin-gated before it
        calls at all, so a tracker key reaches exactly what an ``iss_`` id
        for the same report would, and nothing more.

        Case and padding: the number and the id are exact, because both are
        generated and nobody retypes them. The tracker key is folded on BOTH
        sides — case, because it is the one form a person copies out of an
        email and ``teag-123`` for ``TEAG-123`` is the obvious thing they will
        type; and surrounding whitespace, because the stored value is the
        tracker's string byte for byte (``app/api/support.py::_text`` checks
        ``value.strip()`` for emptiness but stores the original), while every
        surface that hands the key BACK to a reader trims it. Without the
        column side of that, a report whose key arrived padded was visible on
        screen and unreachable by the identifier shown — the one thing this
        was added to prevent. Canonicalizing at the write boundary is the
        deeper fix; it needs a backfill and code this does not own.

        A purely numeric ref is ALWAYS the local number, never a numeric
        tracker key — that predates tracker keys, it is what ``#42`` has
        always meant, and silently preferring the other would change what
        existing links resolve to.

        One statement, not a cheap id lookup with a fallback, and that is
        deliberate: the fallback version did measurably more work for a ref
        that matches nothing than for one that matches a report the caller
        may not see, which is a timing side-channel on exactly the
        distinction the 404 is written to hide.

        Both arms of the ``OR`` must stay indexed, and that is not a tuning
        note — a disjunction is only as indexed as its worst arm, so an
        unindexed ``UPPER(external_key)`` does not merely make tracker-key
        lookups slow, it takes the ORDINARY ``iss_…`` read down with it and
        turns every drawer open into a sequential scan. Migration 0131 adds
        the matching functional partial index; the predicate here is written
        to match it (``external_key IS NOT NULL``), and
        ``test_no_ref_form_costs_a_scan_of_every_report`` asserts the plan
        rather than trusting that it stays that way.
        """
        ref = issue_ref.strip()
        if not ref:
            # No writer can store a blank `external_key` (``mark_external_filed``
            # raises, ``app/api/support.py::_text`` maps blank to NULL) and no
            # id is empty — but an empty ref must miss by construction here,
            # not by relying on that.
            return None
        m = _NUMBER_RE.match(ref)
        if m:
            where, params = "r.number = :n", {"n": int(m.group(1))}
        else:
            # `external_key IS NOT NULL` is redundant against a non-empty
            # `:ref` (SQL never matches NULL) and kept as the statement of
            # intent: NULL is the NORMAL state here — its absence is the
            # outbound send queue — so most rows must never be candidates.
            #
            # The id sorts first, so nothing an external tracker writes can
            # shadow a row addressed by its own id. `LIMIT 2` is how the
            # ambiguity below is detected — see the branch after the query.
            where = "(r.id = :ref OR (r.external_key IS NOT NULL AND UPPER(BTRIM(r.external_key)) = UPPER(:ref)))"
            params = {"ref": ref}
        order = " ORDER BY (r.id = :ref) DESC, r.number DESC LIMIT 2" if not m else ""
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(_ROW_SELECT + f" WHERE {where}{order}"), params).mappings().all()
        if not rows:
            return None
        if m or rows[0]["id"] == ref:
            # The number and the id are unique, so a match on either is the
            # answer however many tracker keys also collided with it.
            return _row(rows[0])
        if len(rows) > 1:
            # An AMBIGUOUS tracker key resolves to nothing, rather than to the
            # newest of the candidates. Picking one was the earlier answer and
            # it was wrong: every write surface resolves a ref and then mutates
            # the row it got back (`add_comment`, `resolve`, `unlink_external`),
            # so a deterministic-but-arbitrary winner does not merely show the
            # wrong report, it redirects a comment or a resolution onto it
            # (Devin Review). Refusing is the safe failure — the reporter is
            # told the ref is not available and the `iss_` id, which is never
            # ambiguous, still works.
            #
            # This is NOT a uniqueness constraint by another name: nothing is
            # refused at WRITE time, so a tracker that pushes a duplicate key
            # still syncs. Only the ambiguous READ declines to guess.
            return None
        return _row(rows[0])

    def list_for_user(
        self,
        user_id: str,
        *,
        status: str | Sequence[str] | None = None,
        limit: int = 50,
        q: str | None = None,
        offset: int = 0,
        filters: QueueFilters | None = None,
    ) -> list[dict[str, Any]]:
        where, params = _mine_where(user_id, q)
        return self._list(where, params, status=status, limit=limit, offset=offset, filters=filters)

    def facets_for_user(
        self,
        user_id: str,
        *,
        wanted: Sequence[str],
        status: str | Sequence[str] | None = None,
        q: str | None = None,
        filters: QueueFilters | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        where, params = _mine_where(user_id, q)
        return self._facets(where, params, status=status, filters=filters, wanted=wanted)

    def list_all(
        self,
        *,
        status: str | Sequence[str] | None = None,
        limit: int = 100,
        exclude_surface: str | None = None,
        exclude_pages: str | None = None,
        q: str | None = None,
        offset: int = 0,
        filters: QueueFilters | None = None,
    ) -> list[dict[str, Any]]:
        where, params = _all_where(exclude_surface, exclude_pages, q)
        return self._list(where, params, status=status, limit=limit, offset=offset, filters=filters)

    def facets_all(
        self,
        *,
        wanted: Sequence[str],
        status: str | Sequence[str] | None = None,
        exclude_surface: str | None = None,
        exclude_pages: str | None = None,
        q: str | None = None,
        filters: QueueFilters | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        where, params = _all_where(exclude_surface, exclude_pages, q)
        return self._facets(where, params, status=status, filters=filters, wanted=wanted)

    def list_for_responders(
        self,
        scope: ResponderScope,
        *,
        status: str | Sequence[str] | None = None,
        limit: int = 100,
        exclude_surface: str | None = None,
        exclude_pages: str | None = None,
        q: str | None = None,
        offset: int = 0,
        filters: QueueFilters | None = None,
    ) -> list[dict[str, Any]]:
        where, params = _responders_where(scope, exclude_surface, exclude_pages, q)
        return self._list(where, params, status=status, limit=limit, offset=offset, filters=filters)

    def count_for_responders(
        self,
        scope: ResponderScope,
        *,
        status: str | Sequence[str] | None = None,
        exclude_surface: str | None = None,
        exclude_pages: str | None = None,
        q: str | None = None,
        filters: QueueFilters | None = None,
    ) -> int:
        where, params = _responders_where(scope, exclude_surface, exclude_pages, q)
        return self._count(where, params, status, filters)

    def facets_for_responders(
        self,
        scope: ResponderScope,
        *,
        wanted: Sequence[str],
        status: str | Sequence[str] | None = None,
        exclude_surface: str | None = None,
        exclude_pages: str | None = None,
        q: str | None = None,
        filters: QueueFilters | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        where, params = _responders_where(scope, exclude_surface, exclude_pages, q)
        return self._facets(where, params, status=status, filters=filters, wanted=wanted)

    def triage_load(
        self,
        *,
        per_responder: int,
        waiting: int,
        exclude_surface: str | None = None,
        exclude_pages: str | None = None,
    ) -> list[dict[str, Any]]:
        where, params = _without_surface(
            *_with_status("TRUE", {"per": per_responder, "waiting": waiting}, ISSUE_STATUS_ACTIVE),
            exclude_surface,
            exclude_pages,
        )
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"""SELECT * FROM (
                              SELECT r.id, r.number, r.title, r.created_at, t.state, t.responder_id, t.set_at,
                                     count(*) OVER (PARTITION BY t.responder_id) AS responder_open,
                                     row_number() OVER (PARTITION BY t.responder_id ORDER BY r.created_at, r.id)
                                       AS responder_rank
                                FROM issue_triage t JOIN issue_reports r ON r.id = t.issue_id
                               WHERE {where}
                            ) ranked
                            WHERE responder_rank <= CASE WHEN responder_id IS NULL THEN :waiting ELSE :per END
                            ORDER BY created_at, id"""
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    @staticmethod
    def _history_where(
        since: datetime,
        until: datetime,
        exclude_surface: str | None,
        exclude_pages: str | None,
    ) -> tuple[str, dict[str, Any]]:
        return _without_surface(
            "m.created_at >= :since AND m.created_at < :until",
            {"since": since, "until": until},
            exclude_surface,
            exclude_pages,
        )

    def responder_history(
        self,
        *,
        since: datetime,
        until: datetime,
        responder_id: str | None = None,
        moves: Sequence[str] = (),
        search: str | None = None,
        limit: int,
        cursor: str | None = None,
        exclude_surface: str | None = None,
        exclude_pages: str | None = None,
    ) -> tuple[list[dict[str, Any]], int | None]:
        where, params = self._history_where(since, until, exclude_surface, exclude_pages)
        if responder_id:
            where += " AND (m.to_responder_id = :responder OR m.from_responder_id = :responder)"
            params["responder"] = responder_id
        if moves:
            where += " AND m.move = ANY(:moves)"
            params["moves"] = list(moves)
        where, params = _with_search(where, params, search, ("r.title",), prefix="term")
        with self._engine.connect() as conn:
            if cursor:
                at = conn.execute(
                    sa.text("SELECT created_at FROM issue_responder_moves WHERE id = :cursor"), {"cursor": cursor}
                ).scalar()
                if at is None:
                    raise UnknownHistoryCursor(cursor)
                where += " AND (m.created_at, m.id) < (:cursor_at, :cursor)"
                params |= {"cursor_at": at, "cursor": cursor}
            source = f"{_HISTORY_FROM} WHERE {where}"
            rows = (
                conn.execute(
                    sa.text(
                        f"""SELECT m.id, m.issue_id, r.number, r.title, m.move, m.from_responder_id,
                                   m.to_responder_id, m.to_responder_kind, m.confidence, m.reason, m.actor_id,
                                   m.actor_name, m.created_at,
                                   (SELECT o.number FROM issue_reports o WHERE o.id = m.related_issue_id)
                                     AS related_number
                              {source}
                             ORDER BY m.created_at DESC, m.id DESC
                             LIMIT :limit"""
                    ),
                    {**params, "limit": limit},
                )
                .mappings()
                .all()
            )
            total = None if cursor else int(conn.execute(sa.text(f"SELECT count(*) {source}"), params).scalar_one())
        return [dict(r) for r in rows], total

    def responder_summary(
        self,
        *,
        since: datetime,
        until: datetime,
        exclude_surface: str | None = None,
        exclude_pages: str | None = None,
    ) -> list[dict[str, Any]]:
        where, params = self._history_where(since, until, exclude_surface, exclude_pages)
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"""SELECT x.responder_id, max(x.kind) AS kind,
                                   count(DISTINCT m.issue_id) FILTER (WHERE x.side = 'to' AND m.move = ANY(:received))
                                     AS received,
                                   count(DISTINCT m.issue_id) FILTER (WHERE x.side = 'from' AND m.move = ANY(:passed))
                                     AS passed_on,
                                   count(DISTINCT m.issue_id) FILTER (WHERE x.side = 'from' AND m.move = :decline)
                                     AS declined,
                                   count(DISTINCT m.issue_id) FILTER (WHERE x.side = 'from' AND (m.move = :withdraw
                                     OR (m.move = :duplicate AND EXISTS (SELECT 1 FROM issue_released_keys k WHERE k.move_id = m.id))))
                                     AS withdrawn,
                                   count(DISTINCT m.issue_id) FILTER (WHERE x.side = 'to' AND (m.move = ANY(:resolved)
                                     OR (m.move = :duplicate AND NOT EXISTS (SELECT 1 FROM issue_released_keys k WHERE k.move_id = m.id))))
                                     AS resolved
                              {_HISTORY_FROM}
                             CROSS JOIN LATERAL (
                               VALUES (m.to_responder_id, m.to_responder_kind, 'to'), (m.from_responder_id, NULL, 'from')
                             ) x(responder_id, kind, side)
                             WHERE x.responder_id IS NOT NULL AND {where}
                             GROUP BY x.responder_id"""
                    ),
                    {
                        **params,
                        "received": list(RECEIVED_MOVES),
                        "passed": list(PASSED_ON_MOVES),
                        "decline": MOVE_DECLINE,
                        "withdraw": MOVE_WITHDRAW,
                        "duplicate": MOVE_DUPLICATE,
                        "resolved": list(RESOLVED_MOVES),
                    },
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def count_for_user(
        self,
        user_id: str,
        *,
        status: str | Sequence[str] | None = None,
        q: str | None = None,
        filters: QueueFilters | None = None,
    ) -> int:
        where, params = _mine_where(user_id, q)
        return self._count(where, params, status, filters)

    def list_shared_with(
        self,
        user_id: str,
        *,
        status: str | Sequence[str] | None = None,
        limit: int = 50,
        exclude_surface: str | None = None,
        exclude_pages: str | None = None,
        q: str | None = None,
        offset: int = 0,
        filters: QueueFilters | None = None,
    ) -> list[dict[str, Any]]:
        where, params = _shared_where(user_id, exclude_surface, exclude_pages, q)
        return self._list(where, params, status=status, limit=limit, offset=offset, filters=filters)

    def count_shared_with(
        self,
        user_id: str,
        *,
        status: str | Sequence[str] | None = None,
        exclude_surface: str | None = None,
        exclude_pages: str | None = None,
        q: str | None = None,
        filters: QueueFilters | None = None,
    ) -> int:
        where, params = _shared_where(user_id, exclude_surface, exclude_pages, q)
        return self._count(where, params, status, filters)

    def facets_shared_with(
        self,
        user_id: str,
        *,
        wanted: Sequence[str],
        status: str | Sequence[str] | None = None,
        exclude_surface: str | None = None,
        exclude_pages: str | None = None,
        q: str | None = None,
        filters: QueueFilters | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        where, params = _shared_where(user_id, exclude_surface, exclude_pages, q)
        return self._facets(where, params, status=status, filters=filters, wanted=wanted)

    def add_participant(self, issue_id: str, user_id: str, *, added_by: str, cap: int) -> bool:
        with self._engine.begin() as conn:
            owner = conn.execute(
                sa.text("SELECT created_by FROM issue_reports WHERE id = :id FOR UPDATE"), {"id": issue_id}
            ).scalar()
            if owner is None:
                raise KeyError(issue_id)
            if owner == user_id:
                raise IssueParticipantIsReporter(issue_id)
            listed = conn.execute(
                sa.text("SELECT user_id FROM issue_participants WHERE issue_id = :id"), {"id": issue_id}
            ).scalars()
            present = set(listed)
            if user_id in present:
                return False
            if len(present) >= cap:
                raise IssueParticipantsFull(cap)
            self._insert_participant(conn, issue_id, user_id, added_by=added_by)
        return True

    def join_participant(self, conn: Any, issue_id: str, user_id: str, *, added_by: str, cap: int) -> bool:
        owner = conn.execute(sa.text("SELECT created_by FROM issue_reports WHERE id = :id"), {"id": issue_id}).scalar()
        if owner is None or owner == user_id:
            return False
        present = set(
            conn.execute(
                sa.text("SELECT user_id FROM issue_participants WHERE issue_id = :id"), {"id": issue_id}
            ).scalars()
        )
        if user_id in present or len(present) >= cap:
            return False
        self._insert_participant(conn, issue_id, user_id, added_by=added_by)
        return True

    @classmethod
    def _insert_participant(cls, conn: Any, issue_id: str, user_id: str, *, added_by: str) -> None:
        conn.execute(
            sa.text(
                "INSERT INTO issue_participants (issue_id, user_id, added_by, added_at) "
                "VALUES (:id, :uid, :by, current_timestamp)"
            ),
            {"id": issue_id, "uid": user_id, "by": added_by},
        )
        cls._participant_event(conn, issue_id, EVENT_ADDED, user_id=user_id, actor_id=added_by)
        cls._queue_participant_send(conn, issue_id, user_id, "add")

    def duplicate_of(self, issue_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT o.id, o.number {_ORIGINAL_OF_SQL}:id"),
                    {"id": issue_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def mark_duplicate(
        self,
        issue_id: str,
        *,
        original_id: str,
        reason: str,
        actor_id: str,
        resolved_by: str,
        version: int,
        default_responder: Responder,
        cap: int = MAX_PARTICIPANTS,
    ) -> MarkedDuplicate:
        if issue_id == original_id:
            raise DuplicateRefused(REFUSED_SAME_REPORT)
        with self._engine.begin() as conn:
            reports = {
                row["id"]: dict(row)
                for row in conn.execute(
                    sa.text(
                        "SELECT id, number, status, external_key, created_by, source_surface, page_url "
                        "FROM issue_reports WHERE id IN (:d, :n) ORDER BY id FOR UPDATE"
                    ),
                    {"d": issue_id, "n": original_id},
                ).mappings()
            }
            duplicate, original = reports.get(issue_id), reports.get(original_id)
            if duplicate is None or original is None:
                raise KeyError(issue_id if duplicate is None else original_id)
            triage = {rid: lock_triage(conn, rid) for rid in sorted(reports)}
            current = triage[issue_id]
            if current is None or current["state"] == "waiting":
                raise DuplicateRefused(REFUSED_NOT_TRIAGED)
            if current["version"] != version:
                raise DuplicateRefused(REFUSED_CHANGED)
            if duplicate["status"] == "resolved":
                raise DuplicateRefused(REFUSED_RESOLVED)
            root = conn.execute(sa.text(f"SELECT o.number {_ORIGINAL_OF_SQL}:id"), {"id": original_id}).scalar()
            if root is not None:
                raise DuplicateRefused(REFUSED_ORIGINAL_IS_DUPLICATE, original_number=int(root))
            if original["status"] == "resolved":
                raise DuplicateRefused(REFUSED_ORIGINAL_RESOLVED)
            if conn.execute(
                sa.text("SELECT 1 FROM issue_duplicates WHERE original_id = :id LIMIT 1"), {"id": issue_id}
            ).first():
                raise DuplicateRefused(REFUSED_HAS_DUPLICATES)
            relinking = conn.execute(
                sa.text(
                    "SELECT 1 FROM issue_relinks WHERE issue_id = :id AND answered_at IS NULL AND error IS NULL "
                    "FOR UPDATE"
                ),
                {"id": issue_id},
            ).first()
            if relinking is not None:
                raise DuplicateRefused(REFUSED_RELINK_PENDING)
            key = duplicate["external_key"]
            released = key is not None and (
                conn.execute(
                    sa.text(
                        "SELECT 1 FROM issue_released_keys WHERE issue_id = :id AND external_key = :key FOR UPDATE"
                    ),
                    {"id": issue_id, "key": key},
                ).first()
                is not None
            )
            withdraws = key is not None and not released
            on_tracker = current["responder_kind"] == "support_tracker"
            if withdraws and not on_tracker:
                raise DuplicateRefused(REFUSED_WITHDRAW)
            end_hold(conn, issue_id, outcome=OUTCOME_STAFF, route=False)
            target = (
                default_responder
                if on_tracker
                else Responder(
                    id=str(current["responder_id"]), name="", description="", kind=str(current["responder_kind"])
                )
            )
            new_version, move_id = set_responder(
                conn,
                issue_id,
                current,
                state="decided",
                responder=target,
                confidence=None,
                reason=reason,
                actor_id=actor_id,
                move=MOVE_DUPLICATE,
                related_issue_id=original_id,
            )
            if withdraws:
                release_for_withdraw(conn, issue_id, str(key), move_id)
            conn.execute(
                sa.text(f"UPDATE issue_reports SET {RESOLVED_SET_SQL} WHERE id = :id"),
                {"id": issue_id, "by": resolved_by, "note": resolution_note(int(original["number"]))},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO issue_duplicates (issue_id, original_id, move_id, marked_at) "
                    "VALUES (:id, :original, :move_id, current_timestamp) "
                    "ON CONFLICT (issue_id) DO UPDATE SET original_id = EXCLUDED.original_id, "
                    "move_id = EXCLUDED.move_id, marked_at = EXCLUDED.marked_at"
                ),
                {"id": issue_id, "original": original_id, "move_id": move_id},
            )
            merged_into = triage[original_id]
            if merged_into is not None and merged_into["responder_id"] is not None:
                insert_move(
                    conn,
                    original_id,
                    move=MOVE_DUPLICATE_RECEIVED,
                    from_responder_id=None,
                    to_id=merged_into["responder_id"],
                    to_kind=merged_into["responder_kind"],
                    confidence=None,
                    reason=reason,
                    actor_id=actor_id,
                    related_issue_id=issue_id,
                )
            added, left_out = self._merge_people(conn, duplicate, original, actor_id=actor_id, cap=cap)
        return MarkedDuplicate(
            version=new_version,
            withdrawn_key=str(key) if withdraws else None,
            added=tuple(added),
            left_out=tuple(left_out),
        )

    def _merge_people(
        self, conn: Any, duplicate: Mapping[str, Any], original: Mapping[str, Any], *, actor_id: str, cap: int
    ) -> tuple[list[str], list[LeftOut]]:
        people = (
            conn.execute(
                sa.text(
                    """SELECT u.id, u.email FROM (
                              SELECT :reporter AS user_id, 0 AS rank, CAST(NULL AS timestamptz) AS added_at
                              UNION ALL
                              SELECT p.user_id, 1, p.added_at FROM issue_participants p WHERE p.issue_id = :d
                           ) c
                           JOIN users u ON u.id = c.user_id
                          WHERE u.active
                          ORDER BY c.rank, c.added_at, c.user_id"""
                ),
                {"reporter": duplicate["created_by"], "d": duplicate["id"]},
            )
            .mappings()
            .all()
        )
        present = set(
            conn.execute(
                sa.text("SELECT user_id FROM issue_participants WHERE issue_id = :id"), {"id": original["id"]}
            ).scalars()
        )
        added: list[str] = []
        left_out: list[LeftOut] = []
        for person in people:
            user_id = str(person["id"])
            if user_id == original["created_by"] or user_id in present:
                continue
            if not may_see(original, user_id):
                reason = SKIPPED_NO_ACCESS
            elif len(present) >= cap:
                reason = SKIPPED_LIMIT
            else:
                self._insert_participant(conn, original["id"], user_id, added_by=actor_id)
                present.add(user_id)
                added.append(user_id)
                continue
            left_out.append(LeftOut(user_id=user_id, email=person["email"], reason=reason))
            self._participant_event(
                conn, original["id"], EVENT_SKIPPED, user_id=user_id, actor_id=actor_id, reason=reason
            )
        return added, left_out

    def remove_participant(self, issue_id: str, user_id: str, *, actor_id: str) -> bool:
        with self._engine.begin() as conn:
            key = conn.execute(
                sa.text("SELECT external_key FROM issue_reports WHERE id = :id FOR UPDATE"), {"id": issue_id}
            ).scalar()
            gone = (
                conn.execute(
                    sa.text(
                        "DELETE FROM issue_participants WHERE issue_id = :id AND user_id = :uid "
                        "RETURNING external_participant_id"
                    ),
                    {"id": issue_id, "uid": user_id},
                )
                .mappings()
                .first()
            )
            if gone is None:
                return False
            event = EVENT_LEFT if actor_id == user_id else EVENT_REMOVED
            self._participant_event(conn, issue_id, event, user_id=user_id, actor_id=actor_id)
            if key is None:
                conn.execute(
                    sa.text(
                        "DELETE FROM issue_participant_sends WHERE issue_id = :id AND user_id = :uid "
                        "AND answered_at IS NULL AND error IS NULL"
                    ),
                    {"id": issue_id, "uid": user_id},
                )
            if key is not None or gone["external_participant_id"] or self._reached_ticket(conn, issue_id, user_id):
                self._queue_participant_send(
                    conn, issue_id, user_id, "remove", external_participant_id=gone["external_participant_id"]
                )
        return True

    @staticmethod
    def _reached_ticket(conn: Any, issue_id: str, user_id: str) -> bool:
        last = (
            conn.execute(
                sa.text(
                    "SELECT action, outcome FROM issue_participant_sends WHERE issue_id = :id AND user_id = :uid "
                    "AND answered_at IS NOT NULL ORDER BY created_at DESC, id DESC LIMIT 1"
                ),
                {"id": issue_id, "uid": user_id},
            )
            .mappings()
            .first()
        )
        return last is not None and last["action"] == "add" and last["outcome"] == "added"

    @staticmethod
    def _queue_participant_send(
        conn: Any, issue_id: str, user_id: str, action: str, *, external_participant_id: str | None = None
    ) -> None:
        conn.execute(
            sa.text(
                """INSERT INTO issue_participant_sends
                          (id, issue_id, user_id, action, email, display_name, external_participant_id,
                           created_at, next_attempt_at)
                   SELECT :sid, :id, u.id, :action, u.email, u.name, :ext, clock_timestamp(), current_timestamp
                     FROM users u WHERE u.id = :uid AND u.email IS NOT NULL"""
            ),
            {
                "sid": f"ips_{uuid4().hex[:16]}",
                "id": issue_id,
                "uid": user_id,
                "action": action,
                "ext": external_participant_id,
            },
        )

    @staticmethod
    def _participant_event(
        conn: Any,
        issue_id: str,
        event: str,
        *,
        user_id: str | None = None,
        actor_id: str | None = None,
        email: str | None = None,
        source: str = "agnes",
        reason: str | None = None,
    ) -> None:
        conn.execute(
            sa.text(
                "INSERT INTO issue_participant_events "
                "(id, issue_id, event, user_id, email, actor_id, source, reason, at) "
                "VALUES (:eid, :id, :event, :uid, :email, :actor, :source, :reason, clock_timestamp())"
            ),
            {
                "eid": f"ipe_{uuid4().hex[:16]}",
                "id": issue_id,
                "event": event,
                "uid": user_id,
                "email": email,
                "actor": actor_id,
                "source": source,
                "reason": reason,
            },
        )

    def list_pending_participant_sends(self, *, limit: int = 20, issue_id: str | None = None) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"""SELECT * FROM (
                              SELECT s.*, r.external_key, r.source_surface, r.page_url,
                                     ROW_NUMBER() OVER (
                                         PARTITION BY s.issue_id, s.user_id ORDER BY s.created_at, s.id
                                     ) AS rn
                                FROM issue_participant_sends s
                                JOIN issue_reports r ON r.id = s.issue_id
                               WHERE s.answered_at IS NULL AND s.error IS NULL
                                 AND (CAST(:issue AS text) IS NULL OR s.issue_id = CAST(:issue AS text))
                                 AND r.external_key IS NOT NULL
                                 AND r.external_error IS NULL
                                 AND {KEY_NOT_RELEASED_SQL}
                                 AND NOT EXISTS (SELECT 1 FROM issue_relinks l
                                                  WHERE l.issue_id = r.id AND l.answered_at IS NULL)
                                 AND NOT (r.external_replies_closed AND EXISTS (
                                     SELECT 1 FROM issue_comments c
                                      WHERE c.issue_id = r.id AND c.{OUTBOUND_AUTHOR_KINDS_SQL}
                                        AND c.external_comment_id IS NULL AND c.external_error IS NULL))
                            ) q
                            WHERE rn = 1 AND next_attempt_at <= current_timestamp
                            ORDER BY created_at, id
                            LIMIT :limit"""
                    ),
                    {"issue": issue_id, "limit": max(1, min(int(limit), 200))},
                )
                .mappings()
                .all()
            )
        return [{k: v for k, v in dict(r).items() if k != "rn"} for r in rows]

    def record_participant_send_answer(
        self, send_id: str, *, outcome: str, external_participant_id: str | None
    ) -> bool:
        with self._engine.begin() as conn:
            send = (
                conn.execute(
                    sa.text(
                        "UPDATE issue_participant_sends SET answered_at = current_timestamp, outcome = :outcome "
                        "WHERE id = :id AND answered_at IS NULL RETURNING issue_id, user_id, action, email"
                    ),
                    {"id": send_id, "outcome": outcome},
                )
                .mappings()
                .first()
            )
            if send is None:
                return False
            if send["action"] == "add" and outcome == "added" and external_participant_id:
                conn.execute(
                    sa.text(
                        "UPDATE issue_participants SET external_participant_id = :ext "
                        "WHERE issue_id = :id AND user_id = :uid"
                    ),
                    {"ext": external_participant_id, "id": send["issue_id"], "uid": send["user_id"]},
                )
            if outcome == "no_account":
                self._participant_event(
                    conn,
                    send["issue_id"],
                    EVENT_NOT_ON_TICKET,
                    user_id=send["user_id"],
                    email=send["email"],
                    source="support_tracker",
                    reason=outcome,
                )
        return True

    def record_failed_participant_send(self, send_id: str, *, base_seconds: int, max_seconds: int) -> int:
        with self._engine.begin() as conn:
            return int(
                conn.execute(
                    sa.text(
                        """UPDATE issue_participant_sends
                              SET attempts = attempts + 1,
                                  next_attempt_at = current_timestamp + make_interval(
                                      secs => LEAST(:max_seconds, :base_seconds * (2 ^ LEAST(attempts, 12))))
                            WHERE id = :id
                        RETURNING attempts"""
                    ),
                    {"id": send_id, "base_seconds": max(1, int(base_seconds)), "max_seconds": max(1, int(max_seconds))},
                ).scalar()
                or 0
            )

    def mark_participant_send_error(self, send_id: str, *, error: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE issue_participant_sends SET error = :error WHERE id = :id AND answered_at IS NULL"),
                {"id": send_id, "error": error[:1000]},
            )

    def tracker_participants_not_users(self, participants: Sequence[Mapping[str, Any]]) -> list[str]:
        emails = sorted({str(p["email"]).lower() for p in participants if p.get("email")})
        if not emails:
            return []
        with self._engine.connect() as conn:
            users = set(
                conn.execute(
                    sa.text("SELECT lower(email) FROM users WHERE lower(email) = ANY(:emails) AND active"),
                    {"emails": emails},
                ).scalars()
            )
        return [e for e in emails if e not in users]

    def _apply_tracker_participants(
        self, conn: Any, issue_id: str, key: str, participants: Sequence[Mapping[str, Any]]
    ) -> tuple[list[dict[str, Any]], list[str]]:
        report = (
            conn.execute(
                sa.text("SELECT created_by, source_surface, page_url FROM issue_reports WHERE id = :id"),
                {"id": issue_id},
            )
            .mappings()
            .one()
        )
        owner = report["created_by"]
        held = [
            dict(r)
            for r in conn.execute(
                sa.text(
                    "SELECT p.user_id, p.external_participant_id, p.tracker_key, lower(u.email) AS email "
                    "FROM issue_participants p LEFT JOIN users u ON u.id = p.user_id WHERE p.issue_id = :id"
                ),
                {"id": issue_id},
            ).mappings()
        ]
        by_ext = {p["external_participant_id"]: p for p in held if p["external_participant_id"]}
        by_email = {p["email"]: p for p in held if p["email"]}
        count = len(held)
        seen: set[str] = set()
        skipped: list[dict[str, Any]] = []
        added: list[str] = []
        for item in participants:
            ext = item.get("id")
            email = str(item["email"]).lower() if item.get("email") else None
            match = by_ext.get(ext)
            if match is not None and email and match["email"] and match["email"] != email:
                match = None
            match = match or (by_email.get(email) if email else None)
            if match is not None:
                seen.add(match["user_id"])
                conn.execute(
                    sa.text(
                        "UPDATE issue_participants SET tracker_key = :key, "
                        "external_participant_id = COALESCE(external_participant_id, :ext) "
                        "WHERE issue_id = :id AND user_id = :uid"
                    ),
                    {"key": key, "ext": ext, "id": issue_id, "uid": match["user_id"]},
                )
                continue
            if email is None:
                continue
            user_id = conn.execute(
                sa.text(
                    "SELECT id FROM users WHERE lower(email) = :email AND active "
                    "ORDER BY created_at NULLS LAST, id LIMIT 1"
                ),
                {"email": email},
            ).scalar()
            if user_id is not None and (user_id == owner or self._removal_pending(conn, issue_id, user_id)):
                continue
            reason = (
                "not_a_user"
                if user_id is None
                else "no_access"
                if not may_see(report, user_id)
                else "limit"
                if count >= MAX_PARTICIPANTS
                else None
            )
            if reason is not None:
                skipped.append({"email": item["email"], "reason": reason})
                self._skipped_once(conn, issue_id, email, reason)
                continue
            conn.execute(
                sa.text(
                    "INSERT INTO issue_participants (issue_id, user_id, added_by, added_at, source, "
                    "external_participant_id, tracker_key) "
                    "VALUES (:id, :uid, NULL, current_timestamp, 'support_tracker', :ext, :key)"
                ),
                {"id": issue_id, "uid": user_id, "ext": ext, "key": key},
            )
            self._participant_event(conn, issue_id, EVENT_ADDED, user_id=user_id, source="support_tracker")
            added.append(user_id)
            seen.add(user_id)
            by_email[email] = {"user_id": user_id, "email": email}
            count += 1
        for gone in (p for p in held if p["tracker_key"] == key and p["user_id"] not in seen):
            conn.execute(
                sa.text("DELETE FROM issue_participants WHERE issue_id = :id AND user_id = :uid"),
                {"id": issue_id, "uid": gone["user_id"]},
            )
            self._participant_event(conn, issue_id, EVENT_REMOVED, user_id=gone["user_id"], source="support_tracker")
        return skipped, added

    @staticmethod
    def _removal_pending(conn: Any, issue_id: str, user_id: str) -> bool:
        return (
            conn.execute(
                sa.text(
                    "SELECT 1 FROM issue_participant_sends WHERE issue_id = :id AND user_id = :uid "
                    "AND action = 'remove' AND answered_at IS NULL AND error IS NULL"
                ),
                {"id": issue_id, "uid": user_id},
            ).first()
            is not None
        )

    def _skipped_once(self, conn: Any, issue_id: str, email: str, reason: str) -> None:
        known = conn.execute(
            sa.text(
                "SELECT 1 FROM issue_participant_events WHERE issue_id = :id AND event = :event "
                "AND lower(email) = :email AND reason = :reason"
            ),
            {"id": issue_id, "event": EVENT_SKIPPED, "email": email, "reason": reason},
        ).first()
        if known is None:
            self._participant_event(conn, issue_id, EVENT_SKIPPED, email=email, source="support_tracker", reason=reason)

    def is_participant(self, issue_id: str, user_id: str) -> bool:
        with self._engine.connect() as conn:
            return (
                conn.execute(
                    sa.text("SELECT 1 FROM issue_participants WHERE issue_id = :id AND user_id = :uid"),
                    {"id": issue_id, "uid": user_id},
                ).first()
                is not None
            )

    def list_participants(self, issue_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """SELECT p.user_id, u.email, u.name, COALESCE(u.active, FALSE) AS active, p.source,
                                  p.added_by, a.name AS added_by_name, a.email AS added_by_email, p.added_at
                             FROM issue_participants p
                             LEFT JOIN users u ON u.id = p.user_id
                             LEFT JOIN users a ON a.id = p.added_by
                            WHERE p.issue_id = :id
                            ORDER BY p.added_at, p.user_id"""
                    ),
                    {"id": issue_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def participant_history(self, issue_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """SELECT e.event, e.user_id, COALESCE(u.email, e.email) AS email, u.name, e.actor_id,
                                  a.name AS actor_name, a.email AS actor_email, e.source, e.reason, e.at
                             FROM issue_participant_events e
                             LEFT JOIN users u ON u.id = e.user_id
                             LEFT JOIN users a ON a.id = e.actor_id
                            WHERE e.issue_id = :id
                            ORDER BY e.at, e.id"""
                    ),
                    {"id": issue_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def count_all(
        self,
        *,
        status: str | Sequence[str] | None = None,
        exclude_surface: str | None = None,
        exclude_pages: str | None = None,
        q: str | None = None,
        filters: QueueFilters | None = None,
    ) -> int:
        where, params = _all_where(exclude_surface, exclude_pages, q)
        return self._count(where, params, status, filters)

    def has_unmirrored(self, *, cutover_at: datetime | None = None) -> bool:
        """Whether any report is still waiting to reach an external tracker.

        The row states ``_deliver_report`` refuses to send
        (``app/services/support_sender.py``): not filed, not permanently
        refused, not resolved locally. Not the backoff or the screenshot
        wait — those decide WHEN a report goes, and a report held by one of
        them is still waiting.

        **The cutover is applied only once one is configured.** This is the
        set-shaped form of ``support_config.cutover_excludes``, in SQL
        because it asks the question of a whole table rather than of a row in
        hand; that function carries the reasoning, including why an absent
        cutover excludes nothing here and everything in
        ``list_pending_reports``. The two are pinned against each other by
        ``test_the_two_surfaces_agree_on_which_reports_are_waiting``, because
        writing this rule twice is how the log line and the admin notice came
        to disagree about it.

        **The row-state triple below is stated in three places** and a fourth
        as the partial index that backs the queue
        (``src/models/issue_reports.py``): here, in ``_deliver_report``, and
        in :meth:`list_pending_reports`. The first two are the pair this
        method's question belongs to and the test above pins them together.

        "Any report at all" was the wrong question and said so on screen: an
        instance that mirrored for months and then retired its tracker has
        every row carrying an ``external_key``, and the caller
        (``app/web/router.py::_support_mirror_gap``) rendered "nothing here is
        mirrored" over a queue visibly showing tracker links. Same trap
        :meth:`any_external_category` was written to avoid, from the other
        side.

        ``EXISTS`` rather than a count, for the reason that method gives: the
        answer is a boolean and Postgres can stop at the first row. This runs
        on a page render, so a count would grow with the table for ever to
        answer a question that never needed the total.
        """
        where = (
            f"r.external_key IS NULL AND r.external_error IS NULL AND r.status <> 'resolved' "
            f"AND {NOT_HELD_FROM_TRACKER_SQL}"
        )
        params: dict[str, Any] = {}
        if cutover_at is not None:
            where += " AND r.created_at >= :cutover"
            params["cutover"] = cutover_at
        with self._engine.connect() as conn:
            return bool(
                conn.execute(sa.text(f"SELECT EXISTS (SELECT 1 FROM issue_reports r WHERE {where})"), params).scalar()
            )

    def any_external_category(self) -> bool:
        """Whether ANY report carries a triage category.

        Read by the web pages to decide whether the Category column exists.
        The configuration alone is not enough: an operator who retires the
        tracker turns the inbound push off, but the categories it already
        stored stay on their rows, and hiding the column would take real,
        still-true data off the page. ``EXISTS`` rather than a count — the
        answer is a boolean and Postgres can stop at the first match.
        """
        with self._engine.connect() as conn:
            return bool(
                conn.execute(
                    sa.text("SELECT EXISTS (SELECT 1 FROM issue_reports WHERE external_category IS NOT NULL)")
                ).scalar()
            )

    @contextmanager
    def locked_reply_state(self, issue_id: str) -> Iterator[tuple[Connection, dict[str, Any] | None]]:
        with self._engine.begin() as conn:
            locked = conn.execute(
                sa.text("SELECT 1 FROM issue_reports WHERE id = :id FOR UPDATE"), {"id": issue_id}
            ).first()
            if locked is None:
                yield conn, None
                return
            row = (
                conn.execute(
                    sa.text(
                        "SELECT r.status, "
                        "(SELECT c.author_kind FROM issue_comments c WHERE c.issue_id = r.id "
                        "AND c.author_kind <> 'support' ORDER BY c.created_at DESC, c.id DESC LIMIT 1) AS last_word, "
                        "(SELECT max(c.created_at) FROM issue_comments c WHERE c.issue_id = r.id "
                        "AND c.author_kind IN ('reporter', 'participant')) AS replied_at, "
                        "(SELECT max(m.created_at) FROM issue_responder_moves m WHERE m.issue_id = r.id "
                        "AND m.move = :awaited) AS awaited_at, "
                        f"t.responder_id, t.responder_kind, t.version, {ANSWER_HELD_SQL} AS answer_held "
                        "FROM issue_reports r LEFT JOIN issue_triage t ON t.issue_id = r.id WHERE r.id = :id"
                    ),
                    {"id": issue_id, "awaited": MOVE_AWAIT_REPORTER},
                )
                .mappings()
                .first()
            )
            yield conn, None if row is None else dict(row)

    def list_comments(self, issue_id: str) -> list[dict[str, Any]]:
        """One thread, each comment carrying the files uploaded onto it.

        ``uploads`` is a list on every comment, empty where there are none,
        so the page never has to branch on a missing key. Two queries rather
        than a join: a join multiplies the comment row by its files and the
        caller would have to undo that, while the second query is one indexed
        read over a table that is empty on almost every instance.

        **Inbound attachments are deliberately NOT here.** A file that came
        FROM the tracker reaches the reader through the comment's own body —
        the sender rewrites it to a minted URL that ``issue_markdown.js``
        renders — so surfacing those rows as well would draw every synced
        picture twice.

        Each upload carries ``sent`` and ``removed``. A file the uploader
        deleted themselves is left out altogether: the person who wrote the
        thread took it off, and there is nobody to tell. The two are told
        apart by the tracker id (see the ``removed_at`` column note).
        """
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT c.*, {AUTOMATED_COMMENT_SQL} AS automated_or_answer FROM issue_comments c "
                        "WHERE c.issue_id = :id ORDER BY c.created_at, c.id"
                    ),
                    {"id": issue_id},
                )
                .mappings()
                .all()
            )
            uploads = (
                conn.execute(
                    sa.text(
                        f"""
                        SELECT id, comment_id, filename, media_type, size_bytes, created_at,
                               {_UPLOAD_MAY_HAVE_CROSSED_SQL} AS sent,
                               (removed_at IS NOT NULL) AS removed
                          FROM issue_comment_uploads
                         WHERE issue_id = :id
                           AND NOT (removed_at IS NOT NULL AND external_attachment_id IS NULL)
                         ORDER BY created_at, id
                        """
                    ),
                    {"id": issue_id},
                )
                .mappings()
                .all()
            )
            # Thread-wide, not per comment: a body may draw a file whose row
            # belongs to ANOTHER comment (an agent quoting their own earlier
            # screenshot), and the page matches on the URL in the body.
            files = (
                conn.execute(
                    sa.text(
                        """
                        SELECT external_attachment_id AS id,
                               (array_agg(filename ORDER BY created_at))[1] AS filename,
                               CASE
                                   WHEN bool_or(removed_at IS NOT NULL) THEN 'removed'
                                   WHEN bool_or(stored_path IS NOT NULL) THEN NULL
                                   WHEN bool_and(fetch_error IS NOT NULL) THEN 'unavailable'
                                   ELSE 'pending'
                               END AS state
                          FROM issue_comment_attachments
                         WHERE issue_id = :id
                         GROUP BY external_attachment_id
                         ORDER BY external_attachment_id
                        """
                    ),
                    {"id": issue_id},
                )
                .mappings()
                .all()
            )
        by_comment: dict[str, list[dict[str, Any]]] = {}
        for upload in uploads:
            by_comment.setdefault(str(upload["comment_id"]), []).append(dict(upload))
        by_state: dict[str, list[dict[str, Any]]] = {"removed": [], "unavailable": [], "pending": []}
        for file in files:
            if file["state"]:
                by_state[file["state"]].append({"id": file["id"], "filename": file["filename"]})
        return [
            {
                **{k: v for k, v in r.items() if k != "automated_or_answer"},
                "automated": bool(r["automated_or_answer"]),
                "uploads": by_comment.get(str(r["id"]), []),
                "removed_attachments": by_state["removed"],
                "unavailable_attachments": by_state["unavailable"],
                "pending_attachments": by_state["pending"],
            }
            for r in rows
        ]

    # -- writes --------------------------------------------------------
    def create(
        self,
        *,
        title: str,
        body: str | None,
        kind: str,
        created_by: str,
        created_by_email: str | None,
        source_surface: str,
        page_url: str | None,
        context: dict[str, Any] | None,
        screenshot_expected: bool = False,
        in_transaction: Callable[[Connection, str], None] | None = None,
    ) -> dict[str, Any]:
        """File one report.

        ``screenshot_expected`` records that the client said an attachment is
        coming on a LATER request. It has to be persisted rather than left in
        the request handler: the outbound send queue is the other reader, and
        without it a worker tick cannot tell a report awaiting an upload from
        an ordinary queued one and files the ticket without the screenshot —
        permanently, because the attachment rides the file operation.
        """
        from src.issue_connectors import requests_threads
        from src.issue_triage import initial_triage

        issue_id = f"iss_{uuid4().hex[:16]}"
        try:
            triage = initial_triage(source_surface=source_surface, page_url=page_url)
        except Exception:
            logger.exception(
                "issue triage could not be planned for %s; the send path holds it by date instead", issue_id
            )
            triage = None
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO issue_reports
                      (id, title, body, kind, status, created_by, created_by_email, source_surface, page_url, context_json,
                       screenshot_expected, created_at, updated_at, last_activity_at)
                    VALUES
                      (:id, :title, :body, :kind, 'open', :created_by, :created_by_email, :source_surface, :page_url,
                       CAST(:context AS jsonb), :screenshot_expected, current_timestamp, current_timestamp, current_timestamp)
                    """
                ),
                {
                    "screenshot_expected": bool(screenshot_expected),
                    "id": issue_id,
                    "title": title,
                    "body": body,
                    "kind": kind,
                    "created_by": created_by,
                    "created_by_email": created_by_email,
                    "source_surface": source_surface,
                    "page_url": page_url,
                    "context": json.dumps(context) if context is not None else None,
                },
            )
            if triage is not None:
                write_initial_triage(conn, issue_id, triage)
            if requests_threads(source_surface=source_surface, page_url=page_url):
                from src.repositories.issue_connectors_pg import request_threads as request_connector_threads

                request_connector_threads(conn, issue_id)
            if in_transaction is not None:
                in_transaction(conn, issue_id)
        if triage is not None and triage.state == "waiting":
            from src.repositories.jobs_pg import notify_job_waiters

            notify_job_waiters(self._engine)
        row = self.get(issue_id)
        if triage is not None and triage.responder is not None and row is not None:
            from app.services.issue_responders import announce_assignment

            announce_assignment(row, triage.responder, 1)
        return row  # type: ignore[return-value]

    def add_comment(
        self,
        issue_id: str,
        *,
        author_id: str | None,
        author_email: str | None,
        author_kind: str,
        body: str,
        author_team: str | None = None,
        author_display_name: str | None = None,
        attachments_expected: int = 0,
        replies_on_closed: bool = False,
        reopens_awaiting: bool = False,
        in_transaction: Callable[[Connection, str], None] | None = None,
        verdict: str | None = None,
        thanks: bool = False,
    ) -> dict[str, Any]:
        """Add one comment to a thread.

        ``attachments_expected`` records that the client said it is about to
        upload that many files on LATER requests, and it has to be persisted
        for the reason ``create``'s ``screenshot_expected`` does: the send
        queue is the other reader, and without it a worker tick cannot tell a
        comment awaiting its uploads from any other and sends it naming
        pictures the tracker does not have. Defaults to ``0`` because three
        non-web callers (CLI, MCP, admin CLI) post ``{body}`` alone and must
        keep sending immediately.
        """
        comment_id = f"isc_{uuid4().hex[:16]}"
        with self._engine.begin() as conn:
            report = (
                conn.execute(
                    sa.text(
                        "SELECT r.created_by, r.external_replies_closed, r.external_key, r.status, "
                        f"(SELECT o.number {_ORIGINAL_OF_SQL}r.id) AS duplicate_of FROM issue_reports r "
                        "WHERE r.id = :id FOR UPDATE OF r"
                    ),
                    {"id": issue_id},
                )
                .mappings()
                .first()
            )
            if report is None:
                raise KeyError(issue_id)
            if report["duplicate_of"] is not None:
                raise IssueMarkedDuplicate(int(report["duplicate_of"]))
            if not takes_replies(
                closed=report["external_replies_closed"],
                external_key=report["external_key"],
                follow_up=replies_on_closed,
            ):
                raise IssueRepliesClosed(issue_id)
            replying = author_kind in ("reporter", "participant")
            hold_state = _reply_hold_state(conn, issue_id) if replying else None
            ruled = hold_state in REPLY_RULE_STATES
            if verdict is not None and not ruled:
                raise VerdictNotExpected(issue_id)
            _insert_comment(
                conn,
                {
                    "id": comment_id,
                    "issue_id": issue_id,
                    "owner": report["created_by"],
                    "author_id": author_id,
                    "author_email": author_email,
                    "author_kind": author_kind,
                    "author_team": author_team,
                    "author_display_name": author_display_name,
                    "body": body,
                    "attachments_expected": int(attachments_expected),
                },
            )
            if in_transaction is not None:
                in_transaction(conn, comment_id)
            if author_kind == "admin":
                end_hold(conn, issue_id, outcome=OUTCOME_STAFF, route=True)
            _touch_activity(conn, issue_id)
            effect = None
            if ruled:
                effect = _apply_reply_rule(
                    conn,
                    issue_id,
                    str(hold_state),
                    verdict=verdict,
                    thanks=thanks,
                    author_id=author_id,
                    by_reporter=author_kind == "reporter",
                )
            elif reopens_awaiting and replying and report["status"] == "awaiting_customer":
                reopened = conn.execute(
                    sa.text(
                        "UPDATE issue_reports r SET status = 'open' "
                        f"WHERE r.id = :id AND r.status = 'awaiting_customer' AND NOT {TRACKER_HOLDS_SQL}"
                    ),
                    {"id": issue_id, "bound_after": None},
                ).rowcount
                if reopened:
                    record_status_move(conn, issue_id, move=MOVE_REPORTER_REPLIED, actor_id=author_id)
            row = (
                conn.execute(sa.text("SELECT * FROM issue_comments WHERE id = :id"), {"id": comment_id})
                .mappings()
                .first()
            )
        return {**dict(row), "hold_effect": effect}

    def record_answer(
        self,
        issue_id: str,
        *,
        connector_id: str,
        connector_name: str,
        author_id: str,
        verdict: str,
        body: str | None,
        message_id: str | None,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            report = conn.execute(
                sa.text("SELECT created_by FROM issue_reports WHERE id = :id FOR UPDATE"), {"id": issue_id}
            ).first()
            if report is None:
                raise KeyError(issue_id)
            current = lock_triage(conn, issue_id)
            hold = (
                conn.execute(
                    sa.text("SELECT * FROM issue_answer_holds WHERE issue_id = :id FOR UPDATE"), {"id": issue_id}
                )
                .mappings()
                .first()
            )
            if hold is None or hold["connector_id"] != connector_id:
                raise AnswerRefused("not_held")
            if hold["verdict"] is not None:
                if _same_answer(
                    conn, hold, connector_id=connector_id, verdict=verdict, body=body, message_id=message_id
                ):
                    return {
                        "comment_id": hold["answer_comment_id"],
                        "verdict": hold["verdict"],
                        "replayed": True,
                        "routed_to": _answer_routed_to(conn, issue_id, hold["verdict"], hold["answered_at"]),
                    }
                raise AnswerRefused("already_answered")
            if hold["state"] != "answering" or current is None or current["responder_id"] is None:
                raise AnswerRefused("not_held", hold["outcome"])
            answered_at = conn.execute(sa.text("SELECT clock_timestamp()")).scalar_one()
            if answered_at >= hold["answer_by"]:
                raise AnswerRefused("not_held", OUTCOME_TIMED_OUT)
            comment_id = None
            if body is not None:
                assert message_id is not None
                comment_id = _insert_automated_comment(
                    conn,
                    issue_id,
                    owner=report[0],
                    connector_id=connector_id,
                    connector_name=connector_name,
                    author_id=author_id,
                    body=body,
                    message_id=message_id,
                )
            solved = verdict == VERDICT_SOLVED
            conn.execute(
                sa.text(
                    "UPDATE issue_answer_holds SET verdict = :verdict, answered_at = :at, answer_comment_id = :k, "
                    "state = :state, resolve_after = :resolve_after WHERE issue_id = :id"
                ),
                {
                    "id": issue_id,
                    "verdict": verdict,
                    "at": answered_at,
                    "k": comment_id,
                    "state": "solved" if solved else "answering",
                    "resolve_after": resolve_after(answered_at) if solved else None,
                },
            )
            if solved:
                conn.execute(
                    sa.text(
                        "UPDATE issue_reports SET status = 'awaiting_customer', updated_at = current_timestamp, "
                        "last_activity_at = current_timestamp WHERE id = :id AND status = 'open'"
                    ),
                    {"id": issue_id},
                )
                insert_move(
                    conn,
                    issue_id,
                    move=MOVE_ANSWER_SOLVED,
                    from_responder_id=None,
                    to_id=current["responder_id"],
                    to_kind=current["responder_kind"],
                    confidence=None,
                    reason=None,
                    actor_id=None,
                    actor_name=connector_name,
                )
            else:
                end_hold(
                    conn,
                    issue_id,
                    outcome=OUTCOME_ESCALATED,
                    route=True,
                    states=("answering",),
                    actor_name=connector_name,
                )
            routed_to = _answer_routed_to(conn, issue_id, verdict, answered_at)
        return {"comment_id": comment_id, "verdict": verdict, "replayed": False, "routed_to": routed_to}

    def record_followup(
        self,
        issue_id: str,
        *,
        connector_id: str,
        connector_name: str,
        author_id: str,
        body: str,
        message_id: str,
        answers_first: bool,
        in_transaction: Callable[[Connection], None],
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            report = (
                conn.execute(
                    sa.text(
                        "SELECT r.created_by, r.external_replies_closed, "
                        f"(SELECT o.number {_ORIGINAL_OF_SQL}r.id) AS duplicate_of FROM issue_reports r "
                        "WHERE r.id = :id FOR UPDATE OF r"
                    ),
                    {"id": issue_id},
                )
                .mappings()
                .first()
            )
            if report is None:
                raise KeyError(issue_id)
            hold = (
                conn.execute(
                    sa.text(
                        "SELECT connector_id, answer_comment_id, verdict, state FROM issue_answer_holds "
                        "WHERE issue_id = :id FOR UPDATE"
                    ),
                    {"id": issue_id},
                )
                .mappings()
                .first()
            )
            answer_comment_id = hold["answer_comment_id"] if hold is not None else None
            replayed = _followup_replay(
                conn,
                connector_id=connector_id,
                message_id=message_id,
                issue_id=issue_id,
                body=body,
                answer_comment_id=answer_comment_id,
            )
            if replayed is not None:
                return {"comment_id": replayed, "replayed": True}
            if not answers_first or hold is None or hold["connector_id"] != connector_id or hold["verdict"] is None:
                raise AnswerRefused("not_answered")
            if report["duplicate_of"] is not None:
                raise IssueMarkedDuplicate(int(report["duplicate_of"]))
            if report["external_replies_closed"]:
                raise IssueRepliesClosed(issue_id)
            in_transaction(conn)
            comment_id = _insert_automated_comment(
                conn,
                issue_id,
                owner=report["created_by"],
                connector_id=connector_id,
                connector_name=connector_name,
                author_id=author_id,
                body=body,
                message_id=message_id,
            )
            if hold["state"] == "solved":
                answered_at = conn.execute(sa.text("SELECT clock_timestamp()")).scalar_one()
                conn.execute(
                    sa.text("UPDATE issue_answer_holds SET resolve_after = :at WHERE issue_id = :id"),
                    {"id": issue_id, "at": resolve_after(answered_at)},
                )
        return {"comment_id": comment_id, "replayed": False}

    def ask_for_person(self, issue_id: str, *, by_reporter: bool) -> bool:
        with self._engine.begin() as conn:
            if (
                conn.execute(sa.text("SELECT 1 FROM issue_reports WHERE id = :id FOR UPDATE"), {"id": issue_id}).first()
                is None
            ):
                raise KeyError(issue_id)
            hold = conn.execute(
                sa.text("SELECT state, outcome FROM issue_answer_holds WHERE issue_id = :id"), {"id": issue_id}
            ).first()
            if hold is None or hold[0] not in ACTIVE_STATES:
                raise AnswerRefused("not_held", hold[1] if hold else None)
            return _ask_for_person(conn, issue_id, outcome=_asked_outcome(by_reporter=by_reporter))

    def resolve_unanswered(self, issue_id: str) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT 1 FROM issue_reports WHERE id = :id FOR UPDATE"), {"id": issue_id})
            due = conn.execute(
                sa.text(f"SELECT 1 FROM issue_answer_holds WHERE issue_id = :id AND {RESOLVE_DUE_SQL}"),
                {"id": issue_id},
            ).first()
            if due is None or not resolve_held(conn, issue_id, outcome=OUTCOME_NO_REPLY, note=SILENCE_NOTE):
                return None
        return self.get(issue_id)

    def resolve(
        self,
        issue_id: str,
        *,
        resolved_by: str,
        resolution_note: str | None,
        actor_id: str | None = None,
        triage_version: int | None = None,
    ) -> dict[str, Any] | None:
        """Close one report. Exactly one concurrent caller wins.

        The guarded ``UPDATE`` is the whole decision — deliberately NOT a
        ``SELECT`` first. Two admins hitting Resolve at the same moment both
        read ``status='open'``, so a read-then-write would let both return
        200 and the loser would silently overwrite who closed it. Reading the
        rowcount instead makes the database the arbiter: the winner updates
        one row, the loser updates none and gets the 409 the API promises.

        **``external_key IS NULL`` is part of the same guard, not a check the
        caller makes first.** An external tracker owns the status of a report
        it holds, and the API reads the key before calling this — but those
        are two transactions, and the outbound filing that sets the key can
        commit in between. The local resolve would then commit against a
        report the tracker had just taken over, the tracker would never learn
        of it, and its next snapshot would reopen the report and strand the
        note. Putting the condition in the UPDATE closes the window for the
        same reason the status condition is there.

        A zero-row update now has three causes and they are three different
        answers, so the follow-up read separates them: the row is gone
        (``None`` -> 404), a tracker owns it (``IssueExternallyManaged`` ->
        409), or someone else just resolved it (``IssueAlreadyResolved`` ->
        409).
        """
        with self._engine.begin() as conn:
            updated = conn.execute(
                sa.text(
                    f"""
                    UPDATE issue_reports r
                       SET {RESOLVED_SET_SQL}
                     WHERE id = :id AND status <> 'resolved'
                       AND (external_key IS NULL OR NOT {KEY_NOT_RELEASED_SQL})
                       AND NOT EXISTS (SELECT 1 FROM issue_relinks l WHERE l.issue_id = r.id
                                       AND l.answered_at IS NULL AND l.error IS NULL)
                    """
                ),
                {"id": issue_id, "by": resolved_by, "note": resolution_note},
            ).rowcount
            if not updated:
                row = (
                    conn.execute(
                        sa.text(
                            f"SELECT status, external_key, {KEY_NOT_RELEASED_SQL} AS owned, "
                            "(SELECT l.from_key FROM issue_relinks l WHERE l.issue_id = r.id "
                            "AND l.answered_at IS NULL AND l.error IS NULL LIMIT 1) AS relinking "
                            "FROM issue_reports r WHERE id = :id"
                        ),
                        {"id": issue_id},
                    )
                    .mappings()
                    .first()
                )
                if row is None:
                    return None
                # Ownership first: a report that is BOTH externally managed
                # and already resolved is the tracker's either way, and
                # "resolve it over there" is the actionable answer.
                if row["external_key"] and row["owned"]:
                    raise IssueExternallyManaged(row["external_key"])
                if row["relinking"] and row["status"] != "resolved":
                    raise IssueExternallyManaged(row["relinking"])
                raise IssueAlreadyResolved(issue_id)
            end_hold(conn, issue_id, outcome=OUTCOME_STAFF, route=False)
            if not record_status_move(conn, issue_id, move=MOVE_RESOLVE, actor_id=actor_id, version=triage_version):
                raise IssueChangedMeanwhile(issue_id)
        return self.get(issue_id)

    def tracker_holds(self, issue_id: str, *, bound_after: datetime | None = None) -> bool:
        with self._engine.connect() as conn:
            return bool(
                conn.execute(
                    sa.text(f"SELECT {TRACKER_HOLDS_SQL} FROM issue_reports r WHERE r.id = :id"),
                    {"id": issue_id, "bound_after": bound_after},
                ).scalar()
            )

    def set_awaiting(
        self,
        issue_id: str,
        *,
        waiting: bool,
        actor_id: str | None,
        triage_version: int | None = None,
        bound_after: datetime | None = None,
    ) -> dict[str, Any] | None:
        before, after = ("open", "awaiting_customer") if waiting else ("awaiting_customer", "open")
        with self._engine.begin() as conn:
            updated = conn.execute(
                sa.text(
                    f"""
                    UPDATE issue_reports r
                       SET status = :after, updated_at = current_timestamp, last_activity_at = current_timestamp
                     WHERE r.id = :id AND r.status = :before AND NOT {TRACKER_HOLDS_SQL}
                    """
                ),
                {"id": issue_id, "before": before, "after": after, "bound_after": bound_after},
            ).rowcount
            if not updated:
                row = (
                    conn.execute(
                        sa.text(
                            f"SELECT r.status, r.external_key, {TRACKER_HOLDS_SQL} AS held "
                            "FROM issue_reports r WHERE r.id = :id"
                        ),
                        {"id": issue_id, "bound_after": bound_after},
                    )
                    .mappings()
                    .first()
                )
                if row is None:
                    return None
                if row["held"]:
                    raise IssueExternallyManaged(row["external_key"] or "")
                raise IssueStatusNotMovable(issue_id, status=row["status"])
            current = lock_triage(conn, issue_id)
            if triage_version is not None and (current is None or current["version"] != triage_version):
                raise IssueChangedMeanwhile(issue_id)
            end_hold(conn, issue_id, outcome=OUTCOME_STAFF, route=True)
            move = MOVE_AWAIT_REPORTER if waiting else MOVE_AWAIT_UNDONE
            record_status_move(conn, issue_id, move=move, actor_id=actor_id)
        return self.get(issue_id)

    def apply_external_change(
        self,
        issue_id: str,
        *,
        status: str,
        external_category: str | None,
        external_updated_at: datetime,
        comments: list[dict[str, Any]],
        # Defaulted, and last, because it is the one field a snapshot need
        # not carry: the UPDATE COALESCEs it, so omitting it preserves what
        # filing set rather than erasing it.
        external_key: str | None = None,
        # Tracker ids support removed from this ticket. Defaulted for the same
        # reason: absent means none.
        removed_attachments: Sequence[str] = (),
        external_replies_closed: bool = False,
        decline: Decline | None = None,
        participants: Sequence[Mapping[str, Any]] | None = None,
        resolved_by: str | None = None,
    ) -> dict[str, Any]:
        """Apply one inbound snapshot from the external tracker, atomically.

        ``participants`` is the ticket's whole list of request participants, applied only with the snapshot;
        the answer's ``skipped_participants`` names the listed people this report did not take.

        **Removals apply whatever the fence decides**, and last, after this
        snapshot's own comments are in. A removal is monotonic — the tracker
        never gives a deleted id back — so there is no ordering for the fence
        to protect, and fencing it would let a delayed push carry a removal
        that then never lands. Last, so a comment arriving with a file support
        has already deleted is written and immediately tombstoned, rather than
        queued for a fetch the tracker would answer ``unknown_issue`` to. See
        :meth:`_apply_removals`.

        **The whole thing is one transaction**, because the caller answers
        ``200`` on success and the sender treats that as durable and never
        re-pushes what it believes landed. A partial apply that still
        answered 200 would lose the rest of the change in silence.

        **The fence is the guarded UPDATE**, deliberately not a ``SELECT``
        first. Each push carries a whole snapshot, and two events on one
        ticket within the same second produce two snapshots racing each
        other; the sender keeps no state to order them with, so the receiver
        is the only side that can. Reading the rowcount makes the database
        the arbiter, exactly as ``resolve()`` does for two admins.

        A zero-row update has two causes that are not the same answer, so a
        follow-up read separates them: no such issue, or a snapshot that is
        not newer than the one already applied.

        ``external_updated_at`` is compared, never ``updated_at`` — see the
        column's note in ``src/models/issue_reports.py``.
        """
        declined_version: int | None = None
        with self._engine.begin() as conn:
            # Locked, so no unlink or refile can land between this read and
            # the removals; the report first, the order every writer of these
            # rows takes (`clear_external_link`, `mark_upload_external`).
            prior = (
                conn.execute(
                    sa.text(
                        "SELECT r.external_key, r.status, r.external_replies_closed, r.resolved_by, "
                        "EXISTS (SELECT 1 FROM issue_released_keys k WHERE k.issue_id = r.id "
                        "AND (COALESCE(CAST(:key AS text), r.external_key) IS NULL "
                        "OR k.external_key = COALESCE(CAST(:key AS text), r.external_key) "
                        "OR (r.external_key IS NULL AND k.cause = 'withdraw'))) AS released "
                        "FROM issue_reports r WHERE r.id = :id FOR UPDATE"
                    ),
                    {"id": issue_id, "key": external_key},
                )
                .mappings()
                .first()
            )
            prior_key = prior["external_key"] if prior else None
            released_key = external_key or prior_key
            if prior and prior["released"]:
                logger.warning(
                    "support change for %s (ticket %s) ignored: the key was released",
                    issue_id,
                    external_key or "unnamed",
                )
                return self._not_applied("released", linked_key=prior_key)
            if prior and prior_key is None and prior["status"] == "resolved" and prior["resolved_by"] is not None:
                logger.warning(
                    "support change for %s (ticket %s) ignored: the report was resolved here while it had no key",
                    issue_id,
                    external_key or "unnamed",
                )
                return self._not_applied("resolved_unlinked")
            if prior_key is not None and external_key is not None and external_key != prior_key:
                logger.warning(
                    "support change for %s from %s ignored: the report is linked to %s",
                    issue_id,
                    external_key,
                    prior_key,
                )
                return self._not_applied("other_ticket", linked_key=prior_key)
            if external_key is not None and self._stale_for_relink(
                conn, issue_id, external_key, status=status, declined_at=decline.at if decline else None
            ):
                logger.warning(
                    "support change for %s (ticket %s) ignored: the report was sent to support again after it",
                    issue_id,
                    external_key,
                )
                return self._not_applied("stale", linked_key=prior_key)
            from_responder_id = None
            if decline is not None and prior:
                with_tracker, from_responder_id = tracker_triage(conn, issue_id)
                if released_key is None or not with_tracker:
                    logger.warning(
                        "decline of %s from %s not applied: the report left the support tracker",
                        issue_id,
                        external_key,
                    )
                    decline = None
                    resolved_by = None
                    status = prior["status"]
            if decline is not None:
                status = "open"
                external_replies_closed = False
            previous = (
                {"status": prior["status"], "replies_closed": prior["external_replies_closed"]} if prior else None
            )
            current = {"status": status, "replies_closed": external_replies_closed, "changed_at": external_updated_at}
            applied = conn.execute(
                sa.text(
                    """
                    UPDATE issue_reports
                       SET status = :status,
                           external_category = :category,
                           external_updated_at = :updated_at,
                           external_replies_closed = :replies_closed,
                           -- COALESCE, not a plain assignment: the key is
                           -- assigned once and never changes, so a snapshot
                           -- that omits it must not erase what filing set.
                           external_key = COALESCE(:external_key, external_key),
                           -- Stamp the resolution on the transition INTO
                           -- resolved and clear it on the way out. A later
                           -- snapshot that still says resolved describes the
                           -- same resolution, so COALESCE keeps the first
                           -- time rather than advancing it on every push.
                           resolved_at = CASE
                               WHEN :is_resolved THEN COALESCE(resolved_at, :updated_at)
                               ELSE NULL
                           END,
                           resolved_by = CASE WHEN :is_resolved THEN resolved_by ELSE NULL END,
                           external_resolved_by = CASE
                               WHEN :is_resolved THEN COALESCE(external_resolved_by, :resolved_by)
                               ELSE NULL
                           END,
                           -- Cleared on the way out with the rest of the
                           -- resolution. Left behind, a note written for an
                           -- earlier resolution reads as if it explained the
                           -- next one, on a report that says open in between.
                           resolution_note = CASE WHEN :is_resolved THEN resolution_note ELSE NULL END,
                           -- Bumped when the STATUS moves, not only when a
                           -- comment arrives. The queue orders on this, and a
                           -- status change is activity by the same definition
                           -- `resolve()` already uses — without this a
                           -- resolve or reopen carrying no comment stays
                           -- buried at its old position. A snapshot that only
                           -- refreshes unchanged metadata leaves it alone.
                           -- CAST because `:status` is also the assignment
                           -- above: one bind used as both a varchar target
                           -- and a comparison leaves Postgres unable to
                           -- deduce its type (`AmbiguousParameter`). Same
                           -- trap `:is_resolved` sidesteps below.
                           last_activity_at = CASE
                               WHEN status IS DISTINCT FROM CAST(:status AS varchar) THEN current_timestamp
                               ELSE last_activity_at
                           END,
                           updated_at = current_timestamp
                     WHERE id = :id
                       AND (external_updated_at IS NULL OR external_updated_at < :updated_at)
                    """
                ),
                # `is_resolved` rather than comparing `:status` again: one
                # bind used as both a varchar assignment and a text
                # comparison leaves Postgres unable to deduce its type
                # (`AmbiguousParameter`), and a cast to silence that would
                # be noise around a question the caller has already answered.
                {
                    "id": issue_id,
                    "status": status,
                    "is_resolved": status == "resolved",
                    "external_key": external_key,
                    "category": external_category,
                    "updated_at": external_updated_at,
                    "replies_closed": external_replies_closed,
                    "resolved_by": resolved_by,
                },
            ).rowcount
            if not applied:
                outcome: dict[str, Any] = self._not_applied("stale" if prior else "unknown_issue")
            else:
                outcome = {
                    **self._apply_snapshot_comments(conn, issue_id, comments),
                    "previous": previous,
                    "current": current,
                    "declined": False,
                }
                if participants is not None and released_key is not None:
                    outcome["skipped_participants"], outcome["participants_added"] = self._apply_tracker_participants(
                        conn, issue_id, str(released_key), participants
                    )
            outcome["attachments_removed"], files = self._apply_removals(conn, issue_id, removed_attachments)
            if applied and decline is None and prior and (prior["status"] == "resolved") != (status == "resolved"):
                record_status_move(
                    conn,
                    issue_id,
                    move=MOVE_SUPPORT_RESOLVE if status == "resolved" else MOVE_SUPPORT_REOPEN,
                )
            if applied and decline is not None and released_key is not None:
                self._detach(conn, issue_id, history_key=released_key)
                declined_version = record_decline(
                    conn, issue_id, released_key, decline, from_responder_id=from_responder_id
                )
                outcome["declined"] = True
        # After the commit, never inside it: a rollback would otherwise leave
        # a row that still says the bytes are here with the bytes gone.
        unlink_removed_files(issue_id, files)
        if outcome["declined"] and decline is not None and declined_version is not None:
            self._announce_decline(issue_id, decline, declined_version)
        elif (outcome.get("current") or {}).get("status") == "resolved":
            from app.services.issue_responders import RESOLVED, close_items

            close_items(issue_id, RESOLVED)
        return outcome

    @staticmethod
    def _stale_for_relink(conn: Any, issue_id: str, key: str, *, status: str, declined_at: datetime | None) -> bool:
        return (
            conn.execute(
                sa.text(
                    "SELECT 1 FROM issue_relinks WHERE issue_id = :id AND from_key = :key "
                    "AND (released_at >= CAST(:at AS timestamptz) "
                    "OR ((:resolved OR fence_old_key) AND answered_at IS NULL))"
                ),
                {"id": issue_id, "key": key, "at": declined_at, "resolved": status == "resolved"},
            ).first()
            is not None
        )

    def _announce_decline(self, issue_id: str, decline: Decline, version: int) -> None:
        from app.services.issue_responders import announce_assignment

        row = self.get(issue_id)
        if row is not None:
            announce_assignment(row, decline.responder, version)

    @staticmethod
    def _not_applied(reason: str, *, linked_key: str | None = None) -> dict[str, Any]:
        return {
            "applied": False,
            "reason": reason,
            "linked_key": linked_key,
            "declined": False,
            "comments_added": 0,
            "attachments_added": 0,
            "last_new_support_comment_id": None,
            "attachments_removed": 0,
        }

    @staticmethod
    def _apply_snapshot_comments(conn: Any, issue_id: str, comments: list[dict[str, Any]]) -> dict[str, Any]:
        """The comment half of an applied snapshot, inside its transaction."""
        owner = conn.execute(sa.text("SELECT created_by FROM issue_reports WHERE id = :id"), {"id": issue_id}).scalar()
        # The thread arrives WHOLE, not as a delta — that is what makes
        # it self-healing — so everything already held is skipped. This
        # also covers echo: a comment Agnes sent carries the id the
        # tracker gave it, and authorship cannot do the job because both
        # reply channels produce reporter-authored comments.
        seen = {
            row[0]
            for row in conn.execute(
                sa.text(
                    "SELECT external_comment_id FROM issue_comments "
                    "WHERE issue_id = :id AND external_comment_id IS NOT NULL"
                ),
                {"id": issue_id},
            ).all()
        }

        added = 0
        attachments_added = 0
        last_new_support_comment_id: str | None = None
        for comment in comments:
            external_id = str(comment["id"])
            if external_id in seen:
                continue
            seen.add(external_id)
            comment_row_id = f"isc_{uuid4().hex[:16]}"
            conn.execute(
                sa.text(
                    """
                    INSERT INTO issue_comments
                      (id, issue_id, issue_owner_id, author_id, author_email, author_kind, body,
                       created_at, external_comment_id, author_display_name)
                    VALUES
                      (:id, :issue_id, :owner, NULL, NULL, :author_kind, :body,
                       :created_at, :external_id, :display_name)
                    """
                ),
                {
                    "id": comment_row_id,
                    "issue_id": issue_id,
                    # Denormalized from `issue_reports.created_by` so the
                    # internal table row-filters without a join. Miss it
                    # and the reporter cannot see the reply written for
                    # them (connectors/internal/access.py).
                    "owner": owner,
                    # Verbatim. The sender classifies identity-first, so
                    # a local guess would label a reporter's own emailed
                    # reply as support in their own thread.
                    "author_kind": comment["author_kind"],
                    "body": comment["body"],
                    # The tracker's timestamp, never `current_timestamp`:
                    # `list_comments` sorts on this, so stamping it now
                    # would put an older reply after a newer one.
                    "created_at": comment["created_at"],
                    "external_id": external_id,
                    "display_name": comment.get("author_display_name"),
                },
            )
            if comment["author_kind"] == "support":
                last_new_support_comment_id = external_id
            # The files that came with it, as REFS. Inside the same
            # transaction as the comment on purpose: a comment whose
            # attachments were written separately could be visible in the
            # thread with its images missing and nothing queued to fetch
            # them, and the sender — which got its 200 — would never
            # re-push it.
            #
            # Only ever reached for a comment this push is INSERTING. A
            # comment already held was skipped above, so a re-pushed
            # snapshot cannot add refs to it; that is what keeps the
            # unique index from firing on an ordinary re-push, and it
            # means an attachment added to an existing tracker comment
            # after the fact does not arrive. The tracker does not permit
            # that (a file is attached by writing a comment), and were it
            # ever to, the fix is a diff against the held refs rather
            # than dropping this guard.
            for attachment in comment.get("attachments") or ():
                attachments_added += 1
                conn.execute(
                    sa.text(
                        """
                        INSERT INTO issue_comment_attachments
                          (id, comment_id, issue_id, external_attachment_id,
                           filename, media_type, size_bytes)
                        VALUES
                          (:id, :comment_id, :issue_id, :external_attachment_id,
                           :filename, :media_type, :size_bytes)
                        """
                    ),
                    {
                        "id": f"ica_{uuid4().hex[:16]}",
                        "comment_id": comment_row_id,
                        "issue_id": issue_id,
                        "external_attachment_id": attachment["external_attachment_id"],
                        "filename": attachment["filename"],
                        "media_type": attachment["media_type"],
                        "size_bytes": attachment["size_bytes"],
                    },
                )
            added += 1

        if added:
            conn.execute(
                sa.text("UPDATE issue_reports SET last_activity_at = current_timestamp WHERE id = :id"),
                {"id": issue_id},
            )

        return {
            "applied": True,
            "reason": "applied",
            "comments_added": added,
            "attachments_added": attachments_added,
            "last_new_support_comment_id": last_new_support_comment_id,
        }

    @staticmethod
    def _apply_removals(conn: Any, issue_id: str, external_ids: Sequence[str]) -> tuple[int, list[tuple[str, str]]]:
        """Tombstone every file support removed, on THIS report only.

        Returns how many rows were newly removed, and EVERY removed row the
        ids name as ``(table, file name)`` to unlink. The stamp is guarded on
        ``removed_at IS NULL``, so a repeat writes nothing and the first
        removal's time is the one kept. The unlink list is not, on purpose:
        the sender re-sends a ticket's whole removal history on every push,
        and that repeat is what retries an unlink that failed, or never ran
        because the process died after the commit. Its cost is one ``stat``
        per file already gone.

        **Both tables**, because a tracker id can name a file support sent in
        (``issue_comment_attachments``) or one the reporter sent out
        (``issue_comment_uploads``). **Scoped by** ``issue_id``, because the
        change is about one ticket and the id is only unique within the
        tracker: another report holding the same id is holding a different
        file, and must not lose it to this push.
        """
        if not external_ids:
            return 0, []
        params = {"issue": issue_id, "ids": list(external_ids)}
        # Remembered on the report, for an upload whose tracker id is not
        # recorded yet (`mark_upload_external`). A union, and written only
        # when it grows, so a repeat writes nothing here either.
        conn.execute(
            sa.text(
                """
                UPDATE issue_reports
                   SET removed_attachment_ids = ARRAY(
                           SELECT DISTINCT unnest(COALESCE(removed_attachment_ids, '{}') || CAST(:ids AS text[]))
                       )
                 WHERE id = :issue
                   AND NOT (CAST(:ids AS text[]) <@ COALESCE(removed_attachment_ids, '{}'))
                """
            ),
            params,
        )
        removed = 0
        files: list[tuple[str, str]] = []
        for table, name_col in (
            ("issue_comment_attachments", "external_attachment_id"),
            ("issue_comment_uploads", "id"),
        ):
            removed += conn.execute(
                sa.text(
                    f"UPDATE {table} SET removed_at = current_timestamp "
                    "WHERE issue_id = :issue AND external_attachment_id = ANY(:ids) AND removed_at IS NULL"
                ),
                params,
            ).rowcount
            names = conn.execute(
                sa.text(
                    f"SELECT DISTINCT {name_col} FROM {table} "
                    "WHERE issue_id = :issue AND external_attachment_id = ANY(:ids) AND removed_at IS NOT NULL"
                ),
                params,
            ).scalars()
            files.extend((table, str(n)) for n in names)
        return removed, files

    def list_pending_attachments(self, *, limit: int = 50) -> list[dict[str, Any]]:
        """Files named by a synced comment whose bytes are not here yet.

        **The absence of ``stored_path`` is the queue**, the same way a NULL
        ``external_key`` is the send queue: nothing marks a row as pending,
        so a transient failure needs no cleanup and a crash mid-fetch leaves
        the row exactly as re-fetchable as it was.

        Ordered by the schedule and then by age so a wedged file yields its
        slot — see migration ``0134``. Served by the partial index, which
        covers precisely this WHERE.

        **Selecting is not claiming, and that is accepted rather than
        overlooked.** No row is locked and no schedule is bumped, so a push's
        background task and a worker tick running together can pick the same
        rows and fetch the same file twice. It costs a repeated download, never
        a wrong result: the write publishes atomically under a unique temporary
        name and :meth:`mark_attachment_stored` is idempotent. Claiming would
        mean ``FOR UPDATE SKIP LOCKED`` and a row that stays claimed when a
        process dies mid-fetch — a stuck file needing a sweeper — which is the
        worse trade for a queue whose entire failure mode is "try again later".
        The report and comment queues have the same shape for the same reason.
        """
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    """
                    SELECT id, issue_id, external_attachment_id, filename, media_type, size_bytes, attempts
                      FROM issue_comment_attachments
                     WHERE stored_path IS NULL
                       AND fetch_error IS NULL
                       AND removed_at IS NULL
                       AND next_attempt_at <= current_timestamp
                     ORDER BY next_attempt_at, created_at
                     LIMIT :limit
                    """
                ),
                {"limit": max(1, int(limit))},
            ).mappings()
            return [dict(row) for row in rows]

    def get_attachment(self, issue_id: str, external_attachment_id: str) -> dict[str, Any] | None:
        """One file on one report, for the serve route.

        Scoped by ``issue_id`` rather than found by its id alone, and that is
        the authorization rather than a convenience: the caller has already
        established that this reporter may read THIS report, so a row that
        does not belong to it must not be reachable by naming its id.

        Two comments may legitimately reference one file, so this can match
        more than one row; it prefers a row whose bytes have landed, because
        every such row points at the same file and only one of them can serve
        it.
        """
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        """
                    SELECT id, issue_id, external_attachment_id, filename, media_type,
                           size_bytes, stored_path, fetch_error, removed_at
                      FROM issue_comment_attachments
                     WHERE issue_id = :issue_id
                       AND external_attachment_id = :external_attachment_id
                     ORDER BY (stored_path IS NULL), created_at
                     LIMIT 1
                    """
                    ),
                    {"issue_id": issue_id, "external_attachment_id": external_attachment_id},
                )
                .mappings()
                .first()
            )
            return dict(row) if row else None

    def mark_attachment_stored(self, attachment_id: str, *, stored_path: str) -> bool:
        """Record that the bytes landed. Clears any earlier failure counter.

        ``attempts`` is reset rather than left standing: it exists to pace
        retries, and a row that has succeeded has nothing left to pace. Left
        behind it would only mislead whoever reads the table next.

        **Refused for a removed row**, and the answer says so: a fetch that
        read the queue before support's removal arrived lands its bytes after
        it, and recording them would serve a file support took away. The
        caller unlinks what it just wrote.
        """
        with self._engine.begin() as conn:
            return bool(
                conn.execute(
                    sa.text(
                        "UPDATE issue_comment_attachments "
                        "SET stored_path = :path, attempts = 0, fetch_faults = 0, fetch_error = NULL "
                        "WHERE id = :id AND removed_at IS NULL"
                    ),
                    {"id": attachment_id, "path": stored_path},
                ).rowcount
            )

    def record_failed_attachment_fetch(
        self, attachment_id: str, *, base_seconds: int, max_seconds: int, file_fault: bool = False
    ) -> tuple[int, int]:
        """A transient fetch failure: back off, and leave the row fetchable.

        The same exponential shape as :meth:`record_failed_comment_send`, for
        the same starvation: the window is ``ORDER BY next_attempt_at LIMIT
        n``, so a handful of files that keep failing would otherwise occupy
        every tick and a screenshot a reporter is waiting for right now would
        never be attempted.
        """
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    """
                    UPDATE issue_comment_attachments
                       SET attempts = attempts + 1,
                           fetch_faults = fetch_faults + CASE WHEN :file_fault THEN 1 ELSE 0 END,
                           next_attempt_at = current_timestamp + make_interval(
                               secs => LEAST(
                                   :max_seconds,
                                   :base_seconds * (2 ^ LEAST(attempts, 12))
                               )
                           )
                     WHERE id = :id
                    RETURNING attempts, fetch_faults
                    """
                ),
                {
                    "id": attachment_id,
                    "base_seconds": max(1, int(base_seconds)),
                    "max_seconds": max(1, int(max_seconds)),
                    "file_fault": bool(file_fault),
                },
            ).first()
        return (int(row[0]), int(row[1])) if row else (0, 0)

    def mark_attachment_error(self, attachment_id: str, *, error: str | None) -> bool:
        with self._engine.begin() as conn:
            return bool(
                conn.execute(
                    sa.text(
                        "UPDATE issue_comment_attachments SET fetch_error = :err WHERE id = :id AND stored_path IS NULL"
                    ),
                    {"id": attachment_id, "err": error},
                ).rowcount
            )

    # -- uploads: the files a reporter attached to their OWN comment ----
    #
    # The mirror image of the attachment methods above, and separate for the
    # reason migration 0137 gives: the lifecycles are inverted, so a shared
    # method would need a flag deciding which half of its own contract it is
    # honouring.

    def create_upload(
        self,
        *,
        upload_id: str,
        comment_id: str,
        issue_id: str,
        filename: str,
        media_type: str,
        size_bytes: int,
        stored_path: str,
        max_uploads: int,
        fenced: bool = False,
    ) -> dict[str, Any] | None:
        """Record one uploaded file, or ``None`` when the comment is full.

        **The cap is decided HERE, under the comment's own row lock, and that
        is the only place it can be decided correctly.** A count taken in the
        route and an insert issued afterwards are two transactions with a gap
        between them: two uploads landing together both read four files and
        both wrote a fifth. The ``FOR UPDATE`` serializes them on the comment
        they share, so the second one reads five and is refused.

        ``None`` rather than an exception because "this comment is full" is an
        ordinary answer the route turns into a typed 400 — the same shape
        ``resolve()``'s guarded UPDATE uses to report a decision it made
        rather than an error it hit.

        ``upload_id`` is minted by the ROUTE (never by the HTTP caller) and
        the bytes are already on disk under it. The row is written last on
        purpose: a crash between them leaves a file nothing points at rather
        than a row whose picture is missing — the first costs disk, the second
        is a broken image on the reporter's thread with no way to repair it.
        """
        with self._engine.begin() as conn:
            report = (
                conn.execute(
                    sa.text(
                        "SELECT r.external_replies_closed, r.external_key, "
                        f"(SELECT o.number {_ORIGINAL_OF_SQL}r.id) AS duplicate_of "
                        "FROM issue_reports r WHERE r.id = :id FOR SHARE OF r"
                    ),
                    {"id": issue_id},
                )
                .mappings()
                .first()
            )
            if report and report["duplicate_of"] is not None:
                raise IssueMarkedDuplicate(int(report["duplicate_of"]))
            if report and not takes_replies(
                closed=report["external_replies_closed"],
                external_key=report["external_key"],
                follow_up=True,
            ):
                raise IssueRepliesClosed(issue_id)
            locked = (
                conn.execute(
                    sa.text(
                        "SELECT external_comment_id, external_error, "
                        "COALESCE(delivery_claimed_until > current_timestamp, false) AS claimed "
                        "FROM issue_comments WHERE id = :id FOR UPDATE"
                    ),
                    {"id": comment_id},
                )
                .mappings()
                .first()
            )
            if locked is None:
                raise KeyError(comment_id)
            if fenced and locked["external_comment_id"]:
                raise UploadFenced("sent")
            if fenced and locked["external_error"]:
                raise UploadFenced("refused")
            if fenced and locked["claimed"]:
                raise UploadFenced("claimed")
            held = int(
                conn.execute(
                    # A file its uploader deleted frees its slot; the sender's
                    # deferral (`count_uploads`) still counts it as landed.
                    sa.text("SELECT COUNT(*) FROM issue_comment_uploads WHERE comment_id = :id AND removed_at IS NULL"),
                    {"id": comment_id},
                ).scalar()
                or 0
            )
            if held >= int(max_uploads):
                return None
            row = (
                conn.execute(
                    sa.text(
                        """
                        INSERT INTO issue_comment_uploads
                          (id, comment_id, issue_id, filename, media_type, size_bytes, stored_path, created_at)
                        VALUES (:id, :comment_id, :issue_id, :filename, :media_type, :size_bytes, :stored_path,
                                current_timestamp)
                        RETURNING id, comment_id, issue_id, filename, media_type, size_bytes, created_at
                        """
                    ),
                    {
                        "id": upload_id,
                        "comment_id": comment_id,
                        "issue_id": issue_id,
                        "filename": filename,
                        "media_type": media_type,
                        "size_bytes": int(size_bytes),
                        "stored_path": stored_path,
                    },
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def get_upload(self, issue_id: str, upload_id: str) -> dict[str, Any] | None:
        """One uploaded file on one report, for the serve route.

        Scoped by ``issue_id`` rather than found by its id alone, and that IS
        the authorization rather than a convenience — the same property
        :meth:`get_attachment` states: the caller has established that this
        person may read THIS report, so a row belonging to another must not be
        reachable by naming its id.
        """
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        """
                        SELECT id, comment_id, issue_id, filename, media_type, size_bytes, stored_path,
                               external_attachment_id, external_error, attempts, removed_at, link_sent_at,
                               COALESCE(send_claimed_until > current_timestamp, false) AS sending
                          FROM issue_comment_uploads
                         WHERE issue_id = :issue_id AND id = :upload_id
                        """
                    ),
                    {"issue_id": issue_id, "upload_id": upload_id},
                )
                .mappings()
                .first()
            )
            return dict(row) if row else None

    def count_uploads(self, comment_id: str) -> int:
        """How many files have actually landed on one comment.

        Two readers, and they ask the same question for opposite reasons: the
        upload route enforces the per-comment ceiling with it, and the
        sender's deferral compares it against ``attachments_expected`` to
        decide whether the comment may go yet.
        """
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text("SELECT COUNT(*) FROM issue_comment_uploads WHERE comment_id = :id"),
                    {"id": comment_id},
                ).scalar()
                or 0
            )

    def latest_upload_at(self, comment_id: str) -> datetime | None:
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text("SELECT MAX(created_at) FROM issue_comment_uploads WHERE comment_id = :id"), {"id": comment_id}
            ).scalar()

    def get_comment(self, comment_id: str) -> dict[str, Any] | None:
        """One comment by id. The upload route needs the comment it is
        binding to — that it exists, and that it belongs to the report the
        caller was authorized for."""
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM issue_comments WHERE id = :id"), {"id": comment_id})
                .mappings()
                .first()
            )
            return dict(row) if row else None

    # -- uploads: the SEND queue (step 3) ------------------------------
    #
    # The absence of ``external_attachment_id`` is the queue, the way a NULL
    # ``external_comment_id`` is for comments; ``external_error`` is for
    # non-retryable outcomes only. Same exponential backoff as every other
    # queue here, and for the same starvation.

    def list_pending_uploads(self, *, limit: int = 10) -> list[dict[str, Any]]:
        """Files that are SENDABLE NOW, oldest schedule first.

        **Joined to the comment and the report, so this means "sendable" and
        not merely "unsent"**, for the reason ``list_pending_comments`` gives
        plus one of its own:

        * the report must have filed. The receiver resolves the ticket from
          the report's own record and answers ``unknown_issue`` — which it
          marks NON-retryable — for one it has not filed, so sending early
          would stamp the file permanently for arriving too soon;
        * the comment must still be unsent. The receiver draws a file into a
          comment AT COMMENT WRITE TIME, so a file whose comment has already
          gone can never appear in the thread; sending it would only put an
          orphan in the ticket's attachment panel.

        **Whether the comment's OTHER files have landed is deliberately not a
        condition.** Sending a file early posts nothing — measured, the upload
        endpoint writes no comment — so there is no reason to hold file one
        while file two is still on its way to this instance. It is the comment
        that waits, not its files.

        Selecting is not claiming, the trade ``list_pending_attachments``
        already documents: a concurrent drain can send the same file twice,
        and the receiver answers the second with a replay of the same id
        because it keys idempotency on this row's id.
        """
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"""
                    SELECT u.id, u.comment_id, u.issue_id, u.filename, u.media_type, u.attempts,
                           r.external_key AS issue_key
                      FROM issue_comment_uploads u
                      JOIN issue_comments c ON c.id = u.comment_id
                      JOIN issue_reports r ON r.id = u.issue_id
                     WHERE u.external_attachment_id IS NULL
                       AND u.external_error IS NULL
                       AND u.removed_at IS NULL
                       AND u.size_bytes <= {WIRE_UPLOAD_MAX_BYTES}
                       AND u.next_attempt_at <= current_timestamp
                       AND c.{OUTBOUND_AUTHOR_KINDS_SQL}
                       AND c.external_comment_id IS NULL
                       AND c.external_error IS NULL
                       AND r.external_key IS NOT NULL
                       AND r.external_error IS NULL
                       AND NOT r.external_replies_closed
                       AND {KEY_NOT_RELEASED_SQL}
                     ORDER BY u.next_attempt_at, u.created_at
                     LIMIT :limit
                    """
                ),
                {"limit": max(1, min(int(limit), 500))},
            ).mappings()
            return [dict(row) for row in rows]

    def list_comment_uploads(self, comment_id: str) -> list[dict[str, Any]]:
        """Every file on one comment with its send state, in attach order.

        What the comment's own delivery reads before it posts: which files
        the tracker already holds (their ids go on the comment), which are
        stamped (they never will), and which are still owed. ``due`` is
        computed by the database rather than compared here, so the schedule
        is judged by the same clock that wrote it.

        A removed file is not on the list at all, whoever removed it: the
        uploader's delete means it must never cross, and support's means the
        tracker no longer holds it, so naming its id would draw nothing.
        """
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    """
                    SELECT id, comment_id, issue_id, filename, media_type, size_bytes, external_attachment_id,
                           external_error, attempts, (next_attempt_at <= current_timestamp) AS due
                      FROM issue_comment_uploads
                     WHERE comment_id = :id AND removed_at IS NULL
                     ORDER BY created_at, id
                    """
                ),
                {"id": comment_id},
            ).mappings()
            return [dict(row) for row in rows]

    def mark_upload_external(
        self, upload_id: str, *, external_attachment_id: str, issue_key: str | None = None
    ) -> bool:
        """Record the id the tracker gave a file. The row leaves the queue.

        ``attempts`` is reset for the reason ``mark_attachment_stored`` gives:
        it paces retries, and a delivered file has nothing left to pace.

        **Guarded on the ticket the request went to** when ``issue_key`` is
        given: the id belongs to that ticket, and if the report was unlinked
        while the request was in flight it is no longer the report's. Writing
        it then would undo the unlink's re-arm and have the re-filed comment
        name an attachment the new ticket does not hold. Returns whether the
        id was recorded; a refused write leaves the file queued.

        **An id support has already removed is tombstoned as it is recorded.**
        The removal can arrive while this file's request is still in flight,
        when the row has no id for it to match; the report remembers every
        removed id (``removed_attachment_ids``) so the same statement that
        records the id applies it, and the bytes come off after.
        """
        recorded = self._ticket_guarded_update(
            "issue_comment_uploads",
            upload_id,
            "external_attachment_id = :ext, attempts = 0, "
            "removed_at = COALESCE(removed_at, CASE WHEN EXISTS ("
            "SELECT 1 FROM issue_reports r WHERE r.id = issue_comment_uploads.issue_id "
            "AND CAST(:ext AS text) = ANY(r.removed_attachment_ids)) THEN current_timestamp END)",
            {"ext": external_attachment_id},
            issue_key,
            lock_report=True,
        )
        if recorded:
            with self._engine.connect() as conn:
                issue_id = conn.execute(
                    sa.text("SELECT issue_id FROM issue_comment_uploads WHERE id = :id AND removed_at IS NOT NULL"),
                    {"id": upload_id},
                ).scalar()
            if issue_id is not None:
                unlink_removed_files(str(issue_id), [("issue_comment_uploads", upload_id)])
        return recorded

    #: How long one delivery's claim lasts. It must outlive the longest
    #: delivery — five files and the comment, each against a 30 s timeout, is
    #: three minutes — with room to spare, and it is the delay before a claim
    #: left by a crashed delivery stops blocking. Released as soon as the
    #: delivery ends, so it is only ever waited out after a crash.
    _DELIVERY_LEASE_SECONDS = 600

    @contextmanager
    def exclusive_sync_run(self) -> Iterator[bool]:
        conn = self._engine.connect()
        try:
            acquired = bool(conn.execute(sa.text("SELECT pg_try_advisory_lock(hashtext('support-sync'))")).scalar())
            conn.commit()
            try:
                yield acquired
            finally:
                if acquired:
                    try:
                        conn.execute(sa.text("SELECT pg_advisory_unlock(hashtext('support-sync'))"))
                        conn.commit()
                    except Exception:
                        conn.invalidate()
                        raise
        finally:
            conn.close()

    @contextmanager
    def claim_comment_delivery(self, comment_id: str) -> Iterator[bool]:
        """Hold the right to deliver one comment, across every process.

        Yields whether the claim was won; never waits for it. Two deliveries
        of one comment — the upload trigger and a worker tick — would each
        read the comment's files, and the receiver keeps whichever payload it
        receives first for that comment id and replays it to the other. Each
        would then record its OWN file list against a thread that holds only
        one of them. The loser defers: the winner is sending it.

        **A lease in the row, not a session lock.** A delivery spends minutes
        waiting on the tracker, and a session-scoped advisory lock would hold a
        pooled connection for all of it, so a handful of slow deliveries could
        drain the pool the API answers from. Taken and released in two short
        transactions instead; a delivery that dies without releasing it is
        reclaimable once ``_DELIVERY_LEASE_SECONDS`` have passed.
        """
        with self._row_lease(
            "issue_comments", "delivery_claimed_until", comment_id, self._DELIVERY_LEASE_SECONDS
        ) as won:
            yield won

    #: How long one file's send claim lasts. ``_TIMEOUT_SECONDS`` bounds each
    #: read and write of the request, not the whole of it, so a large file on
    #: a slow link can take far longer than one timeout; the same margin as
    #: the delivery lease, which is only ever waited out after a crash.
    _PARTICIPANT_LEASE_SECONDS = 120

    @contextmanager
    def claim_participant_send(self, send_id: str) -> Iterator[bool]:
        with self._row_lease(
            "issue_participant_sends", "claimed_until", send_id, self._PARTICIPANT_LEASE_SECONDS
        ) as won:
            yield won

    def participant_send_due(self, send_id: str) -> bool:
        with self._engine.connect() as conn:
            return (
                conn.execute(
                    sa.text(
                        """SELECT 1 FROM issue_participant_sends s
                            WHERE s.id = :id AND s.answered_at IS NULL AND s.error IS NULL
                              AND NOT EXISTS (
                                  SELECT 1 FROM issue_participant_sends o
                                   WHERE o.issue_id = s.issue_id AND o.user_id = s.user_id
                                     AND o.answered_at IS NULL AND o.error IS NULL
                                     AND (o.created_at, o.id) < (s.created_at, s.id))"""
                    ),
                    {"id": send_id},
                ).first()
                is not None
            )

    _UPLOAD_LEASE_SECONDS = 600

    @contextmanager
    def claim_upload_send(self, upload_id: str) -> Iterator[bool]:
        """Hold one file while its bytes are on the wire.

        The send and the uploader's delete are the two writers that must not
        interleave: a delete landing between the send's read and its request
        would tell the reporter a file was gone that support is about to
        receive. The send takes this, re-reads the row and only then posts;
        :meth:`remove_local_upload` never takes it, and its guarded UPDATE
        refuses while it is held. Never waits.

        Only the exclusion: whether the file may have crossed is
        ``send_attempted_at``'s to record (:meth:`mark_upload_send_attempted`),
        so this is released however the send ends.
        """
        with self._row_lease(
            "issue_comment_uploads", "send_claimed_until", upload_id, self._UPLOAD_LEASE_SECONDS
        ) as won:
            yield won

    def mark_upload_send_attempted(self, upload_id: str) -> None:
        """Record, before a file's request goes out, that it may cross.

        Written first and never cleared by the send, so an answer that is
        lost or a process that dies mid-request still leaves the file
        counted as possibly on the tracker (``_UPLOAD_MAY_HAVE_CROSSED_SQL``).
        The first attempt's time is kept.
        """
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE issue_comment_uploads "
                    "SET send_attempted_at = COALESCE(send_attempted_at, current_timestamp) WHERE id = :id"
                ),
                {"id": upload_id},
            )

    @contextmanager
    def _row_lease(self, table: str, column: str, row_id: str, seconds: int) -> Iterator[bool]:
        """A lease stamped into one row: taken, held and released in short
        transactions, so no pooled connection waits on the work it guards.

        **Released only if it is still ours.** The lease written is read back
        and the release matches on it: a holder that outlived its lease must
        not clear the lease of whoever reclaimed the row after it. ``table``
        and ``column`` are this module's own literals, never caller data.
        """
        with self._engine.begin() as conn:
            mine = conn.execute(
                sa.text(
                    f"""
                    UPDATE {table}
                       SET {column} = current_timestamp + make_interval(secs => :lease)
                     WHERE id = :id
                       AND ({column} IS NULL OR {column} <= current_timestamp)
                    RETURNING {column}
                    """
                ),
                {"id": row_id, "lease": seconds},
            ).scalar()

        if mine is None:
            yield False
            return
        try:
            yield True
        finally:
            with self._engine.begin() as conn:
                conn.execute(
                    sa.text(f"UPDATE {table} SET {column} = NULL WHERE id = :id AND {column} = :mine"),
                    {"id": row_id, "mine": mine},
                )

    def remove_local_upload(self, issue_id: str, upload_id: str) -> bool:
        """The uploader's delete of a file that never left this instance.

        Guarded in the UPDATE, not decided by the caller's earlier read: only
        a row no send has been attempted for (``_UPLOAD_MAY_HAVE_CROSSED_SQL``),
        and not already removed. ``False`` when that guard refused, and the
        caller re-reads to say why. The row is
        kept, like a tombstone's, so the comment's announced file count still
        adds up for the sender's deferral (``count_uploads`` counts it).

        **Committed first, then unlinked**, the tombstone's order: a rollback
        can undo a row but not an unlink, so unlinking first would let a failed
        commit leave a live row whose bytes are gone. An unlink failure
        propagates (``OSError``) with the row already removed — nothing serves
        or sends it — and the route's retry of the same delete finishes it
        (:meth:`finish_local_removal`).
        """
        with self._engine.begin() as conn:
            removed = conn.execute(
                sa.text(
                    f"""
                    UPDATE issue_comment_uploads
                       SET removed_at = current_timestamp
                     WHERE issue_id = :issue_id AND id = :upload_id
                       AND NOT {_UPLOAD_MAY_HAVE_CROSSED_SQL} AND removed_at IS NULL
                       -- Never under a send's claim (`claim_upload_send`).
                       AND (send_claimed_until IS NULL OR send_claimed_until <= current_timestamp)
                    """
                ),
                {"issue_id": issue_id, "upload_id": upload_id},
            ).rowcount
        if removed:
            self.finish_local_removal(issue_id, upload_id)
        return bool(removed)

    @staticmethod
    def finish_local_removal(issue_id: str, upload_id: str) -> None:
        """Unlink a locally deleted upload's bytes; raises ``OSError`` on failure.

        Idempotent: an upload already unlinked is a no-op. Called by
        :meth:`remove_local_upload` and again by the route when the uploader
        repeats a delete whose unlink failed.
        """
        unlink_removed_files(issue_id, [("issue_comment_uploads", upload_id)], strict=True)

    def record_failed_upload_send(self, upload_id: str, *, base_seconds: int, max_seconds: int) -> int:
        """A transient send failure: back off, and leave the file queued.

        The same exponential shape as :meth:`record_failed_attachment_fetch`,
        for the same starvation: the window is ``ORDER BY next_attempt_at
        LIMIT n``, so a few files that keep failing would otherwise occupy
        every tick. Returns the new attempt count, which the sender also uses
        to decide when a file stops holding its comment back.
        """
        with self._engine.begin() as conn:
            return int(
                conn.execute(
                    sa.text(
                        """
                        UPDATE issue_comment_uploads
                           SET attempts = attempts + 1,
                               next_attempt_at = current_timestamp + make_interval(
                                   secs => LEAST(
                                       :max_seconds,
                                       :base_seconds * (2 ^ LEAST(attempts, 12))
                                   )
                               )
                         WHERE id = :id
                        RETURNING attempts
                        """
                    ),
                    {
                        "id": upload_id,
                        "base_seconds": max(1, int(base_seconds)),
                        "max_seconds": max(1, int(max_seconds)),
                    },
                ).scalar()
                or 0
            )

    def mark_upload_external_error(self, upload_id: str, *, error: str | None, issue_key: str | None = None) -> bool:
        """Stamp a NON-retryable outcome on one file. Clearable, like every
        ``external_error``: :meth:`clear_external_link` releases it.

        ``issue_key`` for a refusal the tracker returned (guarded like
        :meth:`mark_comment_external`); ``None`` for a failure of this
        instance's own, such as bytes gone from disk, which no ticket changes.
        """
        return self._ticket_guarded_update(
            "issue_comment_uploads", upload_id, "external_error = :err", {"err": error}, issue_key
        )

    def mark_uploads_left_out(self, comment_id: str, *, named: list[str] | None, error: str) -> int:
        """Stamp every file on a SENT comment that the comment does not carry.

        Called only AFTER the comment is recorded as sent, never before: a
        file is given up when the comment has actually left, not when it was
        about to, so an outage that fails both loses nothing. Once the comment
        is out the stamp is simply the truth — the receiver draws files at
        comment write time, so nothing sent from here on could reach the
        thread.

        ``named`` is the ids the comment went out with, and a file is left out
        when its id is not among them — **not** merely when it has no id. The
        queue drain can put a file on the tracker while the comment is being
        sent without it, so "has an id" does not mean "is in the thread".
        ``None`` means the caller does not know what the comment named (a file
        that landed after the comment had already gone), and then only files
        with no id at all are certain to be outside it.
        """
        where = (
            "comment_id = :id AND external_error IS NULL AND removed_at IS NULL AND link_sent_at IS NULL"
            " AND (external_attachment_id IS NULL"
        )
        params: dict[str, Any] = {"id": comment_id, "err": error}
        if named is not None:
            where += " OR NOT (external_attachment_id = ANY(:named))"
            params["named"] = list(named)
        with self._engine.begin() as conn:
            return int(
                conn.execute(
                    sa.text(f"UPDATE issue_comment_uploads SET external_error = :err WHERE {where})"), params
                ).rowcount
                or 0
            )

    def mark_uploads_linked(self, comment_id: str, upload_ids: Sequence[str]) -> None:
        if not upload_ids:
            return
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE issue_comment_uploads SET link_sent_at = COALESCE(link_sent_at, current_timestamp) "
                    "WHERE comment_id = :comment_id AND id = ANY(:ids)"
                ),
                {"comment_id": comment_id, "ids": list(upload_ids)},
            )

    def record_dropped_uploads(self, comment_id: str, external_attachment_ids: list[str], *, error: str) -> None:
        """Stamp the files the receiver named in ``dropped_attachment_ids``.

        Those rows keep their ``external_attachment_id`` — the tracker DOES
        hold the file, in its attachment panel — and gain an
        ``external_error`` saying it is not in the thread. That pair is the
        record of the two sides disagreeing, which is what the field exists
        to report and what a log line alone would lose: the comment leaves the
        queue the moment it is marked sent, so nothing would ever look again.
        """
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE issue_comment_uploads SET external_error = :err "
                    "WHERE comment_id = :id AND external_attachment_id = ANY(:ext)"
                ),
                {"id": comment_id, "ext": list(external_attachment_ids), "err": error},
            )

    def oldest_pending_comment_id(self, issue_id: str) -> str | None:
        """The id of the oldest not-yet-sent reporter comment on one issue.

        Answers "may this comment go now?" for the immediate send path, which
        must not overtake an older unsent comment on the same issue — nothing
        reorders a tracker thread after the fact.

        **Per issue, deliberately, rather than filtering the shared queue.**
        Scanning ``list_pending_comments``'s window and picking this issue out
        in Python has a hole exactly where it matters: with a backlog longer
        than the window, this issue's comments fall outside it, the caller
        finds no earlier entry and sends — the overtake the check exists to
        prevent, under precisely the conditions that make ordering matter. One
        indexed row has no window to fall out of.

        Served by the same partial index as the queue (migration 0125,
        widened by 0135), and its kind filter is the same
        ``OUTBOUND_AUTHOR_KINDS_SQL``. That is not tidiness: widening one of
        the two alone would let an admin's reply overtake an older unsent one,
        which is the reordering this function exists to prevent.
        """
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text(
                    f"""
                    SELECT c.id FROM issue_comments c
                     WHERE c.issue_id = :id
                       AND c.{OUTBOUND_AUTHOR_KINDS_SQL}
                       AND c.external_comment_id IS NULL
                       AND c.external_error IS NULL
                     ORDER BY c.created_at, c.id
                     LIMIT 1
                    """
                ),
                {"id": issue_id},
            ).scalar()

    def mark_external_filed(self, issue_id: str, *, external_key: str, in_description: Sequence[str] = ()) -> bool:
        """Record that this report now exists in the external tracker.

        Returns whether the link was actually recorded.

        **The guard is in the UPDATE, mirroring ``resolve()``\'s.** The sender
        checks ``status`` before a request that may take 30 seconds, and
        ``resolve()`` only refuses while ``external_key`` is set — which it is
        not during that window. So an admin closing the report mid-flight won
        the race, and this method then handed its status to the tracker
        anyway: the next inbound snapshot reopened a report Agnes had closed,
        and the resolution note was stranded. Making the two UPDATEs guard on
        each other means exactly one of them wins.

        What this does NOT undo is the ticket the tracker already created —
        that request was made before either write. A pre-send claim could
        prevent it, at the cost of a claim that leaks on a crash and blocks
        the report for ever, which is a worse failure than an orphan ticket a
        human can close. The caller logs loudly instead.

        Setting ``external_key`` is what hands the report's status over: from
        here the tracker is the system of record for it, and the local
        Resolve is refused (``app/api/issues.py``). Until it is set, the
        absence of the key IS the retry queue.

        **A blank key is refused, not stored.** ``resolve()``'s guard is
        ``external_key IS NULL``, so ``''`` reads as externally managed: it
        would refuse the local Resolve on a report no tracker holds and name
        the empty string as where to go and close it instead. The inbound
        receiver already normalises a blank ``issue_key`` to NULL
        (``app/api/support.py::_text``); this is the same guard on the
        outbound side, which is the only other caller that could introduce
        the state. It raises rather than no-ops because a sender handing over
        a blank key is broken, and silence would leave the report looking
        delivered while it sits unfiled for ever.
        """
        key = (external_key or "").strip()
        if not key:
            raise ValueError(f"external_key must be a non-empty string (issue {issue_id})")
        with self._engine.begin() as conn:
            filed = bool(
                conn.execute(
                    sa.text(
                        "UPDATE issue_reports AS r "
                        "   SET external_key = :key, external_filed_at = current_timestamp, "
                        "       status = CASE WHEN r.external_key IS NULL AND r.status = 'awaiting_customer' "
                        "                     THEN 'open' ELSE r.status END, "
                        "       updated_at = current_timestamp "
                        " WHERE r.id = :id AND r.external_error IS NULL "
                        f"  AND {NOT_HELD_FROM_TRACKER_SQL} "
                        "   AND ((external_key IS NULL AND status <> 'resolved') "
                        "        OR (external_key = :key AND external_filed_at IS NULL))"
                    ),
                    {"id": issue_id, "key": key},
                ).rowcount
            )
            if filed and in_description:
                conn.execute(
                    sa.text(
                        "UPDATE issue_comments SET external_comment_id = 'description:' || id "
                        "WHERE issue_id = :id AND id = ANY(:ids) AND external_comment_id IS NULL "
                        f"AND external_error IS NULL AND {OUTBOUND_AUTHOR_KINDS_SQL}"
                    ),
                    {"id": issue_id, "ids": list(in_description)},
                )
            return filed

    def held_conversation(self, issue_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            hold = (
                conn.execute(
                    sa.text(
                        "SELECT h.ended_at, c.name FROM issue_answer_holds h "
                        "JOIN issue_connectors c ON c.id = h.connector_id "
                        "WHERE h.issue_id = :id AND h.ended_at IS NOT NULL"
                    ),
                    {"id": issue_id},
                )
                .mappings()
                .first()
            )
            if hold is None:
                return None
            comments = (
                conn.execute(
                    sa.text(
                        "SELECT c.id, c.body, c.created_at, c.author_kind, c.author_display_name, c.author_email, "
                        f"c.author_id, {AUTOMATED_COMMENT_SQL} AS automated, "
                        "(COALESCE(c.attachments_expected, 0) > 0 OR btrim(COALESCE(c.body, '')) = '' OR EXISTS "
                        "(SELECT 1 FROM issue_comment_uploads u WHERE u.comment_id = c.id)) AS stays_live "
                        f"FROM issue_comments c WHERE c.issue_id = :id AND c.{OUTBOUND_AUTHOR_KINDS_SQL} "
                        "AND c.external_comment_id IS NULL AND c.external_error IS NULL AND c.created_at <= :ended "
                        "ORDER BY c.created_at, c.id"
                    ),
                    {"id": issue_id, "ended": hold["ended_at"]},
                )
                .mappings()
                .all()
            )
        held = list(takewhile(lambda c: not c["stays_live"], comments))
        if not held:
            return None
        return {"connector": hold["name"], "comments": [dict(c) for c in held]}

    def mark_external_error(self, issue_id: str, *, error: str | None) -> bool:
        """Record — or clear — a NON-RETRYABLE outbound failure on a report.

        Setting it takes the row out of the send queue; passing ``None``
        puts it back. Both directions matter: ``external_error`` exists for
        the 400-class answers that retrying cannot fix, and a transient
        failure misclassified as permanent would otherwise strand the report
        with nothing left able to send it.

        Returns whether the write applied.

        **Setting an error requires that no key was recorded**, the mirror of
        the guard :meth:`mark_external_filed` carries. Two senders can be in
        flight at once — the write path's background task and a worker tick —
        and if one is answered with a key while the other is refused
        permanently, unguarded writes leave a row holding BOTH. That row is
        filed, so the local Resolve is refused; and it carries an error, so
        ``list_pending_comments`` drops its thread — every later reply from
        that reporter would sit unsent for ever. The two outcomes are
        mutually exclusive, and the database is what enforces it.

        Clearing (``error=None``) is unguarded: that is the recovery path,
        and a row holding both is exactly what it has to be able to repair.
        """
        if error is None:
            self._update(issue_id, "external_error = NULL", {})
            return True
        with self._engine.begin() as conn:
            return bool(
                conn.execute(
                    sa.text(
                        "UPDATE issue_reports SET external_error = :err, updated_at = current_timestamp "
                        " WHERE id = :id AND external_key IS NULL"
                    ),
                    {"id": issue_id, "err": error},
                ).rowcount
            )

    def record_failed_send(self, issue_id: str, *, base_seconds: int, max_seconds: int) -> int:
        """Count one transient failure and push the report's next attempt out.

        Returns the new attempt count. This is what makes the queue FAIR: the
        window is ``ORDER BY next_attempt_at LIMIT n``, so a report nobody can
        deliver has to move out of the way or it occupies every future batch
        and newer reports are never attempted at all.

        **Bounded exponential, capped, and computed in SQL.** In Python the
        delay would be measured against this process's clock while the column
        is compared against the database's, which drift; and two workers
        recording a failure on the same row would each write a count derived
        from the value they read rather than from the value that is there.
        ``external_attempts + 1`` in the UPDATE is both correct under
        concurrency and one round trip.

        The shift is clamped before it is used as an exponent — an unbounded
        one overflows to an interval Postgres refuses, which would turn a
        report that merely keeps failing into a write error every tick.
        """
        with self._engine.begin() as conn:
            return int(
                conn.execute(
                    sa.text(
                        """
                        UPDATE issue_reports
                           SET external_attempts = external_attempts + 1,
                               next_attempt_at = current_timestamp + make_interval(
                                   secs => LEAST(
                                       :max_seconds,
                                       :base_seconds * (2 ^ LEAST(external_attempts, 12))
                                   )
                               ),
                               updated_at = current_timestamp
                         WHERE id = :id
                        RETURNING external_attempts
                        """
                    ),
                    {
                        "id": issue_id,
                        "base_seconds": max(1, int(base_seconds)),
                        "max_seconds": max(1, int(max_seconds)),
                    },
                ).scalar()
                or 0
            )

    def record_failed_comment_send(self, comment_id: str, *, base_seconds: int, max_seconds: int) -> int:
        """The comment-level counterpart of :meth:`record_failed_send`.

        Same reason, same shape: the comment window is ordered with a LIMIT,
        so threads whose oldest reply keeps failing would otherwise fill every
        tick and a newer thread's reply would never be attempted. The
        per-issue cap does not cover this — it bounds how many comments ONE
        issue may take, not how many issues.

        **What this does NOT do is reorder a thread.** The schedule decides
        which threads the queue offers; within a thread
        :meth:`oldest_pending_comment_id` still sees every unsent reporter
        comment regardless of its schedule, because a comment that jumped an
        older unsent sibling is wrong permanently rather than merely late.
        """
        with self._engine.begin() as conn:
            return int(
                conn.execute(
                    sa.text(
                        """
                        UPDATE issue_comments
                           SET external_attempts = external_attempts + 1,
                               next_attempt_at = current_timestamp + make_interval(
                                   secs => LEAST(
                                       :max_seconds,
                                       :base_seconds * (2 ^ LEAST(external_attempts, 12))
                                   )
                               )
                         WHERE id = :id
                        RETURNING external_attempts
                        """
                    ),
                    {
                        "id": comment_id,
                        "base_seconds": max(1, int(base_seconds)),
                        "max_seconds": max(1, int(max_seconds)),
                    },
                ).scalar()
                or 0
            )

    def mark_comment_external_error(self, comment_id: str, *, error: str | None, issue_key: str | None = None) -> bool:
        """The comment-level counterpart. Same clearable contract.

        It exists separately because a comment whose issue answers 404 would
        otherwise retry for ever on its own schedule. ``issue_key`` guards it
        like :meth:`mark_comment_external`.
        """
        return self._ticket_guarded_update(
            "issue_comments", comment_id, "external_error = :err", {"err": error}, issue_key
        )

    def list_pending_reports(
        self,
        *,
        cutover_at: datetime | None,
        limit: int = 50,
        screenshot_deadline: datetime | None = None,
        min_age_seconds: int = 0,
    ) -> list[dict[str, Any]]:
        """Reports filed at or after ``cutover_at`` that have not been sent.

        **``cutover_at=None`` selects NOTHING.** Unset means "mirror
        nothing", never "mirror everything" — and ``support_config.
        cutover_at()`` also returns ``None`` for an UNPARSEABLE value, so a
        typo in the operator's config must fail toward silence. The other
        direction backfills a tenant that has run Agnes for months: one
        ticket per historical report and one email per ticket, to people who
        filed long ago. That is not a mistake anybody can take back.

        **A locally resolved report is excluded.** ``resolve()`` deliberately
        permits closing a report with no ``external_key`` — an instance with
        no tracker, or one whose send has not landed, must still be able to
        work its own queue. Filing such a report afterwards would raise a
        ticket for something already closed, MAIL the reporter about it, and
        hand the tracker ownership of its status, so the next inbound
        snapshot would reopen it.

        The comparison is ``>=`` so a report filed in the same instant the
        operator named is mirrored. ``limit`` is what bounds one tick.

        **A report still waiting for its screenshot is held back**, until
        ``screenshot_deadline``. The attachment rides the file operation and
        there is no "attach it later", so a tick that files during the upload
        window costs that report its screenshot permanently. The deadline is
        what keeps the deferral from being unbounded: a capture that never
        arrives costs a delay, never the report itself. ``None`` disables the
        hold entirely, which is what a caller that does not care about
        attachments passes.
        """
        if cutover_at is None:
            return []
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        # Deliberately NOT `_ROW_SELECT`: that carries a
                        # correlated COUNT(*) of comments per row, and the
                        # send path never reads it — up to `limit` wasted
                        # subqueries per tick for a discarded column.
                        # Only the id: `deliver_report` takes one and
                        # re-reads the row itself, so selecting more would
                        # read every pending report twice per tick.
                        f"""SELECT r.id FROM issue_reports r
                             WHERE r.external_key IS NULL
                                AND r.external_error IS NULL
                                AND r.status <> 'resolved'
                                AND {NOT_HELD_FROM_TRACKER_SQL}
                                AND r.created_at >= :cutover
                                AND r.next_attempt_at <= current_timestamp
                                AND r.created_at <= current_timestamp - make_interval(secs => :min_age)
                                AND (
                                     NOT r.screenshot_expected
                                     OR r.screenshot_path IS NOT NULL
                                     OR CAST(:shot_deadline AS timestamptz) IS NULL
                                     OR r.created_at <= CAST(:shot_deadline AS timestamptz)
                                )
                              ORDER BY r.next_attempt_at, r.number
                              LIMIT :limit"""
                    ),
                    {
                        "cutover": cutover_at,
                        "limit": max(1, min(int(limit), 500)),
                        "shot_deadline": screenshot_deadline,
                        "min_age": min_age_seconds,
                    },
                )
                .mappings()
                .all()
            )
        return [{"id": r["id"]} for r in rows]

    def list_pending_comments(self, *, limit: int = 100, per_issue_limit: int = 20) -> list[dict[str, Any]]:
        """Reporter comments that are SENDABLE NOW, grouped by issue.

        Three conditions, each load-bearing:

        * ``OUTBOUND_AUTHOR_KINDS_SQL`` — everything written HERE, which
          since 2026-09-22 includes an admin's reply in ``/admin/issues``. It
          excludes exactly one kind, ``support``, and that is a comment which
          arrived FROM the tracker: sending it back would put the tracker's
          own words on its own ticket twice. Composed rather than typed out,
          because the partial index (migration 0135) is built from the same
          constant and a planner proves the implication only when the two
          texts match.
        * ``external_comment_id IS NULL`` — the echo guard. A comment that
          ARRIVED from the tracker already carries its id, and authorship
          cannot tell the two apart: both reply channels produce
          reporter-authored comments.
        * ``external_error IS NULL`` — same clearable non-retryable contract
          as the report level.

        **Joined to the report, so this means "sendable now" rather than
        merely "unsent".** The tracker resolves the ticket from the Agnes
        issue id, so a comment whose report has not filed has nowhere to land,
        and one whose report carries a permanent error never will. Without the
        join those comments stay queued for ever — and since the window is
        capped, one chatty reporter on a report that failed to file would hold
        a fixed slice of every tick indefinitely while other issues' replies
        were never reached.

        **A thread's eligibility is its OLDEST pending comment's schedule, not
        each row's own.** Filtering `next_attempt_at` per row looks equivalent
        and is not: it removes only the backed-off oldest comment, leaving its
        later siblings in the window — where ``_deliver_comment`` refuses every
        one of them, because they are not the thread's oldest unsent comment.
        The thread would then occupy up to ``per_issue_limit`` rows per tick
        while sending nothing, which is the starvation this schedule exists to
        prevent, wearing a different hat. ``FIRST_VALUE`` carries the oldest
        row's due time across the partition so the whole thread stands down
        together.

        **No one issue may take more than ``per_issue_limit`` of the
        window.** Groups are ordered by their oldest pending comment, so a
        thread whose OLDEST comment keeps failing sorts first for ever — and a
        chatty one would then fill the whole window, leaving every tick to do
        one failed send, ninety-nine skips and no useful work for anybody
        else. That is the same starvation the report JOIN above prevents, one
        level in; capping each issue's slice bounds what one stuck thread can
        do to everyone else's replies.

        **Ordered by each issue's OLDEST pending comment, then by time.**
        Grouping is what lets the caller stop one issue at its first failure
        without abandoning the rest of the batch. Ordering the GROUPS by
        ``MIN(created_at)`` rather than by ``issue_id`` is what makes the
        window time-fair: ids are ``iss_<random hex>``, so ordering by the id
        picks which issues make the cut at random and starves the rest.
        Within an issue it is strictly oldest-first, because a failed first
        comment and a delivered second puts the conversation backwards in the
        tracker permanently — nothing reorders a thread after the fact.
        """
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"""
                        SELECT * FROM (
                            SELECT c.*,
                                   ROW_NUMBER() OVER (
                                       PARTITION BY c.issue_id ORDER BY c.created_at, c.id
                                   ) AS rn,
                                   MIN(c.created_at) OVER (PARTITION BY c.issue_id) AS thread_started,
                                   FIRST_VALUE(c.next_attempt_at) OVER (
                                       PARTITION BY c.issue_id ORDER BY c.created_at, c.id
                                   ) AS thread_due
                              FROM issue_comments c
                              JOIN issue_reports r ON r.id = c.issue_id
                             WHERE c.{OUTBOUND_AUTHOR_KINDS_SQL}
                               AND c.external_comment_id IS NULL
                               AND c.external_error IS NULL
                               AND r.external_key IS NOT NULL
                               AND r.external_error IS NULL
                               AND {KEY_NOT_RELEASED_SQL}
                        ) ranked
                         WHERE rn <= :per_issue
                           AND thread_due <= current_timestamp
                         ORDER BY thread_started, issue_id, created_at, id
                         LIMIT :limit
                        """
                    ),
                    {
                        "limit": max(1, min(int(limit), 500)),
                        "per_issue": max(1, min(int(per_issue_limit), 100)),
                    },
                )
                .mappings()
                .all()
            )
        # `rn` / `thread_started` are windowing scaffolding, not columns of
        # the row the caller handles.
        return [{k: v for k, v in dict(r).items() if k not in ("rn", "thread_started", "thread_due")} for r in rows]

    #: Every column that describes the external link, cleared together. The
    #: fence is in here for a reason of its own: left behind, a timestamp
    #: from the link that was just removed keeps refusing every later
    #: snapshot that is not newer than it, which is the same "stuck for
    #: ever" failure the unlink exists to end, one layer down. A sender bug
    #: that stamped a FUTURE timestamp is the worst version of it.
    #:
    #: ``issue_comments.external_comment_id`` is deliberately NOT in here:
    #: repairing a thread merged onto the wrong report is a different
    #: repair, and clearing those ids would orphan comments the tracker
    #: still owns and re-arm them for sending.
    _EXTERNAL_COLUMNS = (
        "external_key",
        "external_filed_at",
        "external_updated_at",
        "external_error",
        "external_category",
        "external_replies_closed",
        "external_key_history",
    )

    @classmethod
    def _detach(cls, conn: Any, issue_id: str, *, history_key: str | None = None) -> int:
        assignments = ", ".join(
            f"{column} = DEFAULT" for column in cls._EXTERNAL_COLUMNS if column != "external_key_history"
        )
        history = (
            "external_key_history = DEFAULT"
            if history_key is None
            else "external_key_history = array_append(external_key_history, CAST(:key AS text))"
        )
        conn.execute(
            sa.text(
                f"UPDATE issue_reports SET {assignments}, {history}, external_attempts = 0, "
                "removed_attachment_ids = NULL, "
                "next_attempt_at = current_timestamp, updated_at = current_timestamp WHERE id = :id"
            ),
            {"id": issue_id, "key": history_key},
        )
        released_comments = int(
            conn.execute(
                sa.text(
                    "UPDATE issue_comments SET external_error = NULL, external_attempts = 0, "
                    "       next_attempt_at = current_timestamp "
                    "WHERE issue_id = :id AND external_error IS NOT NULL"
                ),
                {"id": issue_id},
            ).rowcount
            or 0
        )
        conn.execute(
            sa.text(
                "UPDATE issue_comment_uploads u SET external_attachment_id = NULL, external_error = NULL, "
                "       attempts = 0, next_attempt_at = current_timestamp "
                "  FROM issue_comments c "
                " WHERE c.id = u.comment_id AND u.issue_id = :id "
                "   AND c.external_comment_id IS NULL"
                "   AND u.removed_at IS NULL"
            ),
            {"id": issue_id},
        )
        return released_comments

    def clear_external_link(self, issue_id: str) -> dict[str, Any] | None:
        """Release a report from the external tracker that owns its status.

        Returns the refreshed row plus ``cleared_external_key``; ``None``
        when there is no such report; raises
        :class:`IssueNotExternallyManaged` when the report is neither linked
        NOR stamped with a send failure — when nothing is holding it.

        **It releases a permanently-failed report too, not only a linked
        one.** ``external_error`` is documented as clearable precisely so one
        misclassified failure cannot strand a report for ever — but such a
        report never got a key, so keying this on ``external_key`` alone
        would leave the stranded rows with no route out at all. That is this
        feature's own trap, one column over.

        **The counterpart to ``resolve()``'s ``external_key IS NULL``
        guard.** Setting the key hands a report's status to the tracker, and
        until this existed nothing could hand it back: a sender pushing a
        wrong ``issue_id``, or a tracker that no longer exists, left the
        report unresolvable on every surface with SQL as the only recovery.

        **It RELEASES rather than severs.** A tracker that still holds the
        item re-asserts it on its next push (``apply_external_change``
        COALESCEs the key back on), so an unnecessary unlink undoes itself.
        Nothing tombstones the report against a re-link, on purpose: that
        would trade this trap for a report that can never be linked again.

        **``SELECT … FOR UPDATE`` first, which is the opposite of
        ``resolve()``** and not an oversight. ``resolve()`` cannot read
        first because two admins would both see ``status='open'`` and both
        win; the guarded UPDATE is what makes the database the arbiter
        there. Here the OLD key is the point — it is what the audit row and
        the admin's confirmation name, and Postgres cannot ``RETURNING`` a
        value the same statement overwrote. The row lock is what makes the
        read-then-write atomic: a concurrent unlink, or an inbound push
        re-linking, blocks until this transaction commits instead of
        interleaving with it.
        """
        with self._engine.begin() as conn:
            # `status` rides along on the SAME locked read, so the refusal
            # below can carry it. A caller that looked it up afterwards
            # would be racing a concurrent `resolve()` in either direction.
            current = (
                conn.execute(
                    sa.text(
                        "SELECT external_key, external_error, external_replies_closed, status "
                        "FROM issue_reports WHERE id = :id FOR UPDATE"
                    ),
                    {"id": issue_id},
                )
                .mappings()
                .first()
            )
            if current is None:
                return None
            cleared = current["external_key"]
            # `is None`, NOT falsiness. `resolve()`'s guard is `external_key
            # IS NULL`, so an EMPTY STRING is externally managed as far as
            # it is concerned — the report is refused there. Treating `''`
            # as "nothing to clear" here would refuse the one route that
            # can free it, which is this feature's own trap reappearing at
            # the edge. The receiver already normalises a blank `issue_key`
            # to NULL (`app/api/support.py::_text`), but
            # `mark_external_filed` does not, so the state is one unguarded
            # caller away rather than impossible.
            # A report stamped with a permanent SEND failure is stuck in
            # the same way and has the same one route out — and it never got
            # a key, so keying this on `external_key` alone would refuse
            # exactly the rows that most need releasing. Both states are
            # "the external mirror is holding this report".
            if cleared is None and current["external_error"] is None and not current["external_replies_closed"]:
                raise IssueNotExternallyManaged(issue_id, status=current["status"])
            released_comments = self._detach(conn, issue_id)
        row = self.get(issue_id)
        if row is None:
            return None
        return {**row, "cleared_external_key": cleared, "released_comments": released_comments}

    def record_withdraw_answer(self, issue_id: str, *, key: str, outcome: str, answered_key: str | None) -> bool:
        with self._engine.begin() as conn:
            linked = conn.execute(
                sa.text("SELECT external_key FROM issue_reports WHERE id = :id FOR UPDATE"), {"id": issue_id}
            ).first()
            move_id = conn.execute(
                sa.text(
                    """UPDATE issue_released_keys
                          SET withdraw_answered_at = current_timestamp, withdraw_outcome = :outcome,
                              withdraw_next_attempt_at = NULL, withdraw_error = NULL
                        WHERE issue_id = :id AND external_key = :key AND cause = 'withdraw'
                          AND withdraw_answered_at IS NULL
                    RETURNING move_id"""
                ),
                {"id": issue_id, "key": key, "outcome": outcome},
            ).scalar()
            if move_id is None:
                return False
            if answered_key and answered_key != key:
                conn.execute(
                    sa.text(
                        """INSERT INTO issue_released_keys
                             (issue_id, external_key, cause, move_id, released_at, withdraw_answered_at,
                              withdraw_outcome)
                           VALUES (:id, :key, 'withdraw', :move_id, current_timestamp, current_timestamp, :outcome)
                           ON CONFLICT (issue_id, external_key) DO NOTHING"""
                    ),
                    {"id": issue_id, "key": answered_key, "move_id": move_id, "outcome": outcome},
                )
            if linked is not None and linked[0] == key:
                self._detach(conn, issue_id, history_key=key)
        return True

    def rebind_external_key(self, issue_id: str, *, from_key: str, to_key: str) -> bool:
        with self._engine.begin() as conn:
            return self._rebind(conn, issue_id, from_key=from_key, to_key=to_key)

    @staticmethod
    def _rebind(conn: Any, issue_id: str, *, from_key: str, to_key: str) -> bool:
        params = {"id": issue_id, "from_key": from_key, "to_key": to_key}
        if from_key == to_key:
            return bool(
                conn.execute(
                    sa.text(
                        "UPDATE issue_reports SET external_replies_closed = false, updated_at = current_timestamp "
                        "WHERE id = :id AND external_key = :from_key AND external_replies_closed"
                    ),
                    params,
                ).rowcount
            )
        moved = conn.execute(
            sa.text(
                """
                UPDATE issue_reports
                   SET external_key = :to_key,
                       external_key_history = array_append(external_key_history, CAST(:from_key AS text)),
                       external_replies_closed = false,
                       removed_attachment_ids = NULL,
                       last_activity_at = current_timestamp,
                       updated_at = current_timestamp
                 WHERE id = :id AND external_key = :from_key
                """
            ),
            params,
        ).rowcount
        if not moved:
            return False
        reopened = conn.execute(
            sa.text(
                "UPDATE issue_reports SET status = 'open', resolved_at = NULL, resolved_by = NULL, "
                "external_resolved_by = NULL, resolution_note = NULL WHERE id = :id AND status = 'resolved'"
            ),
            params,
        ).rowcount
        if reopened:
            record_status_move(conn, issue_id, move=MOVE_SUPPORT_FOLLOW_UP, reason=f"follow-up ticket {to_key}")
        conn.execute(
            sa.text(
                "UPDATE issue_comment_uploads u SET external_attachment_id = NULL, external_error = NULL, "
                "       attempts = 0, next_attempt_at = current_timestamp "
                "  FROM issue_comments c "
                " WHERE c.id = u.comment_id AND u.issue_id = :id "
                "   AND c.external_comment_id IS NULL AND c.external_error IS NULL "
                "   AND u.external_attachment_id IS NOT NULL AND u.removed_at IS NULL"
            ),
            params,
        )
        return True

    def record_relink_answer(self, issue_id: str, *, from_key: str, answered_key: str) -> bool:
        with self._engine.begin() as conn:
            report = (
                conn.execute(
                    sa.text("SELECT external_key, status FROM issue_reports WHERE id = :id FOR UPDATE"),
                    {"id": issue_id},
                )
                .mappings()
                .first()
            )
            answered = conn.execute(
                sa.text(
                    """UPDATE issue_relinks
                          SET answered_at = current_timestamp, answered_key = :to_key, error = NULL,
                              next_attempt_at = NULL
                        WHERE issue_id = :id AND from_key = :from_key AND answered_at IS NULL
                    RETURNING issue_id"""
                ),
                {"id": issue_id, "from_key": from_key, "to_key": answered_key},
            ).first()
            if answered is None or report is None:
                return False
            linked = report["external_key"]
            if linked is None and report["status"] == "resolved":
                logger.warning(
                    "issue %s was resolved here while support took it again as %s; not linking it",
                    issue_id,
                    answered_key,
                )
            elif linked is None or linked == answered_key:
                conn.execute(
                    sa.text(
                        "UPDATE issue_reports SET external_key = :to_key, "
                        "external_filed_at = COALESCE(external_filed_at, current_timestamp), "
                        "external_key_history = array_remove(external_key_history, CAST(:to_key AS text)), "
                        "last_activity_at = current_timestamp, updated_at = current_timestamp WHERE id = :id"
                    ),
                    {"id": issue_id, "to_key": answered_key},
                )
            elif linked != from_key or not self._rebind(conn, issue_id, from_key=from_key, to_key=answered_key):
                logger.warning(
                    "issue %s is linked to %s, so the relink's answer %s was not linked", issue_id, linked, answered_key
                )
        return True

    def mark_comment_external(self, comment_id: str, *, external_comment_id: str, issue_key: str | None = None) -> bool:
        """Record the id the tracker gave a comment Agnes sent.

        This is the echo guard: the next inbound snapshot carries that
        comment back and skips it on this id.

        ``issue_key`` guards the write on the ticket the request went to (see
        :meth:`_ticket_guarded_update`). Returns whether it was recorded.
        """
        return self._ticket_guarded_update(
            "issue_comments", comment_id, "external_comment_id = :ext", {"ext": external_comment_id}, issue_key
        )

    def _ticket_guarded_update(
        self,
        table: str,
        row_id: str,
        set_clause: str,
        params: dict[str, Any],
        issue_key: str | None,
        *,
        lock_report: bool = False,
    ) -> bool:
        """An outcome the TRACKER returned, written only if it still applies.

        The answer belongs to the ticket the request went to. An unlink that
        commits while the request is in flight re-arms the row for whichever
        ticket the report files as next, and writing the old ticket's answer
        afterwards would undo that: a comment recorded as sent to a ticket the
        report no longer points at, or a file stamped refused by it. So with
        ``issue_key`` the write requires the report's current ``external_key``
        to match, and a refused write leaves the row queued. ``None`` is an
        unguarded write, for callers that are not relaying a tracker answer.

        ``table`` and ``set_clause`` come from this class's own callers, never
        from input; both tables carry ``issue_id``.

        ``lock_report`` takes the report's row lock first, for a write whose
        ``set_clause`` reads the report: it then waits for a push applying to
        the same report (which locks it first too) and reads what that push
        committed, instead of a snapshot from before it.
        """
        if table not in ("issue_comments", "issue_comment_uploads"):
            raise ValueError(f"no ticket-guarded update for {table!r}")
        where = "id = :id"
        bound: dict[str, Any] = {**params, "id": row_id}
        if issue_key is not None:
            where += (
                f" AND EXISTS (SELECT 1 FROM issue_reports r WHERE r.id = {table}.issue_id AND r.external_key = :key)"
            )
            bound["key"] = issue_key
        with self._engine.begin() as conn:
            if lock_report:
                conn.execute(
                    sa.text(
                        f"SELECT 1 FROM issue_reports WHERE id = (SELECT issue_id FROM {table} WHERE id = :id) FOR UPDATE"
                    ),
                    {"id": row_id},
                )
            return bool(conn.execute(sa.text(f"UPDATE {table} SET {set_clause} WHERE {where}"), bound).rowcount)

    def set_screenshot(self, issue_id: str, relative_path: str) -> None:
        self._update(issue_id, "screenshot_path = :v", {"v": relative_path})

    def expected_screenshot_refusal(self, issue_id: str, *, within_seconds: float) -> str | None:
        with self._engine.connect() as conn:
            return _screenshot_refusal(conn, issue_id, within_seconds, lock=False)

    def set_expected_screenshot(
        self, issue_id: str, relative_path: str, place: Callable[[], None], *, within_seconds: float
    ) -> str | None:
        with self._engine.begin() as conn:
            refusal = _screenshot_refusal(conn, issue_id, within_seconds, lock=True)
            if refusal is not None:
                return refusal
            place()
            conn.execute(
                sa.text("UPDATE issue_reports SET screenshot_path = :v, updated_at = current_timestamp WHERE id = :id"),
                {"v": relative_path, "id": issue_id},
            )
        return None

    def mark_webhook_delivered(self, issue_id: str) -> None:
        self._update(issue_id, "webhook_delivered_at = current_timestamp", {})

    # -- helpers -------------------------------------------------------
    def _list(
        self,
        where: str,
        params: dict[str, Any],
        *,
        status: str | Sequence[str] | None,
        limit: int,
        offset: int = 0,
        filters: QueueFilters | None = None,
    ) -> list[dict[str, Any]]:
        where, params = _with_status(*_with_filters(where, params, filters), status)
        order = QUEUE_ORDERS[filters.order if filters else "activity"]
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(_ROW_SELECT + f" WHERE {where} ORDER BY {order} LIMIT :limit OFFSET :offset"),
                    {**params, "limit": max(1, min(int(limit), 500)), "offset": max(0, int(offset))},
                )
                .mappings()
                .all()
            )
        return [_row(r) for r in rows]

    def _count(
        self,
        where: str,
        params: dict[str, Any],
        status: str | Sequence[str] | None,
        filters: QueueFilters | None = None,
    ) -> int:
        where, params = _with_status(*_with_filters(where, params, filters), status)
        with self._engine.connect() as conn:
            return int(
                conn.execute(sa.text(f"SELECT COUNT(*) FROM issue_reports r WHERE {where}"), params).scalar() or 0
            )

    def _facets(
        self,
        where: str,
        params: dict[str, Any],
        *,
        status: str | Sequence[str] | None,
        filters: QueueFilters | None,
        wanted: Sequence[str],
    ) -> dict[str, list[dict[str, Any]]]:
        chosen = filters or QueueFilters()

        def scope(skip: str) -> tuple[str, dict[str, Any]]:
            narrowed = _with_filters(where, params, chosen, skip=skip)
            return narrowed if skip == "status" else _with_status(*narrowed, status)

        out: dict[str, list[dict[str, Any]]] = {}
        with self._engine.connect() as conn:

            def grouped(sql: str, bound: dict[str, Any]) -> list[Any]:
                return list(conn.execute(sa.text(sql), bound).all())

            if "status" in wanted:
                w, p = scope("status")
                got = {
                    value: int(n)
                    for value, n in grouped(f"SELECT r.status, COUNT(*) FROM issue_reports r WHERE {w} GROUP BY 1", p)
                }
                out["status"] = [{"value": value, "count": got.get(value, 0)} for value in ISSUE_STATUSES]
            if "team" in wanted and chosen.team_map is not None:
                w, p = scope("team")
                rows = grouped(
                    f"SELECT {_TEAM_SQL} AS v, COUNT(*) FROM issue_reports r WHERE {w} GROUP BY 1",
                    {**p, **chosen.team_map.params()},
                )
                out["team"] = [{"value": v, "count": int(n)} for v, n in rows]
            if "category" in wanted:
                w, p = scope("category")
                rows = grouped(
                    f"SELECT {_CATEGORY_SQL}, COUNT(*) FROM issue_reports r WHERE {w} GROUP BY 1",
                    {**p, "category_none": NO_CATEGORY},
                )
                out["category"] = [{"value": v, "count": int(n)} for v, n in rows]
            if "reporter" in wanted:
                w, p = scope("reporter")
                rows = grouped(
                    "SELECT v, e, n FROM (SELECT r.created_by AS v, max(r.created_by_email) AS e, COUNT(*) AS n, "
                    "row_number() OVER (ORDER BY COUNT(*) DESC, r.created_by) AS rank FROM issue_reports r "
                    f"WHERE {w} GROUP BY r.created_by) ranked "
                    "WHERE rank <= :most OR v = ANY(:picked) ORDER BY rank",
                    {**p, "picked": list(chosen.reporters), "most": _REPORTER_FACET_LIMIT},
                )
                out["reporter"] = [{"value": v, "email": e, "count": int(n)} for v, e, n in rows]
            if "parked" in wanted:
                w, p = scope("parked")
                n = conn.execute(
                    sa.text(f"SELECT COUNT(*) FROM issue_reports r WHERE {w} AND r.external_error IS NOT NULL"), p
                ).scalar()
                out["parked"] = [{"value": "parked", "count": int(n or 0)}]
            if "created" in wanted:
                w, p = scope("created")
                windows = list(QUEUE_CREATED_DAYS.items())
                picks = ", ".join(
                    f"COUNT(*) FILTER (WHERE r.created_at >= current_timestamp - make_interval(days => {days}))"
                    for _, days in windows
                )
                row = conn.execute(sa.text(f"SELECT {picks} FROM issue_reports r WHERE {w}"), p).one()
                out["created"] = [{"value": key, "count": int(n)} for (key, _), n in zip(windows, row, strict=True)]
        for key, picked, extra in (
            ("team", chosen.teams, {}),
            ("category", chosen.categories, {}),
            ("reporter", chosen.reporters, {"email": None}),
        ):
            if key in out:
                seen = {item["value"] for item in out[key]}
                out[key] += [{"value": v, **extra, "count": 0} for v in picked if v not in seen]
        return out

    def _update_comment(self, comment_id: str, set_clause: str, params: dict[str, Any]) -> None:
        """Comment-level sibling of :meth:`_update`.

        ``issue_comments`` has no ``updated_at``, which is the one reason this
        is not the same helper.
        """
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(f"UPDATE issue_comments SET {set_clause} WHERE id = :id"),
                {**params, "id": comment_id},
            )

    def _update(self, issue_id: str, set_clause: str, params: dict[str, Any]) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(f"UPDATE issue_reports SET {set_clause}, updated_at = current_timestamp WHERE id = :id"),
                {**params, "id": issue_id},
            )
