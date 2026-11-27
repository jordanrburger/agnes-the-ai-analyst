from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

from src.issue_answer_hold import OUTCOME_REPORTER_RESOLVED
from src.issue_connectors import (
    FEED_SCAN_LIMIT,
    PENDING_COMMENTS_MAX,
    RETENTION_DAYS,
    SEQUENCE_BATCH,
    withheld_from_connectors,
)
from src.service_accounts import is_person

AUTHOR_KINDS = {"reporter": "reporter", "participant": "participant", "admin": "staff", "support": "support"}
SUPPORT_TRACKER_NAME = "Support tracker"
MAINTENANCE_SEQUENCE_ROUNDS = 20
THREAD_REQUESTS_MAX = 100
ANSWER_REQUESTS_MAX = 100

logger = logging.getLogger(__name__)


def _repo() -> Any:
    from src.repositories import issue_connectors_repo

    return issue_connectors_repo()


def report_url(base_url: str, issue_id: str) -> str:
    return f"{base_url}/me/issues?report={quote(issue_id, safe='')}"


def comment_view(comment: Mapping[str, Any]) -> dict[str, Any]:
    kind = str(comment["author_kind"])
    return {
        "comment_id": comment["id"],
        "body": comment["body"],
        "author": {
            "kind": AUTHOR_KINDS.get(kind, kind),
            "name": comment["author_display_name"] or comment["author_name"] or comment["author_email"],
            "agnes_user_id": comment["author_id"],
        },
        "files": int(comment["files"]),
        "created_at": comment["created_at"],
        "automated": bool(comment["automated"]),
    }


class Responders:
    def __init__(self, *, people: bool) -> None:
        self._people = people
        self._rubric: Any = None
        self._groups: dict[str, tuple[Any, list[dict[str, Any]]]] = {}

    def _load(self) -> Any:
        if self._rubric is None:
            from src.issue_triage import load_rubric

            self._rubric = load_rubric()
        return self._rubric

    def _group(self, responder_id: str) -> tuple[Any, list[dict[str, Any]]]:
        if responder_id not in self._groups:
            from src.issue_triage import resolve_responder
            from src.repositories import user_group_members_repo

            responder = resolve_responder(self._load(), responder_id)
            members = user_group_members_repo().list_members_for_group(responder.group_id) if responder.group_id else []
            self._groups[responder_id] = responder, members
        return self._groups[responder_id]

    def tracker_name(self) -> str:
        return next((r.name for r in self._load().responders if r.kind == "support_tracker"), SUPPORT_TRACKER_NAME)

    def view(self, responder_id: str | None, kind: str | None, report: Mapping[str, Any]) -> dict[str, Any] | None:
        if responder_id is None:
            return None
        from app.services.issue_responders import responder_name, responder_people

        view: dict[str, Any] = {"id": responder_id, "name": responder_name(self._load(), responder_id), "kind": kind}
        if self._people and kind == "group":
            responder, members = self._group(responder_id)
            view["people"], view["people_more"] = responder_people(responder, report, members)
        return view

    def routes_to(self, report: Mapping[str, Any]) -> dict[str, Any] | None:
        responder_id, kind = report["responder_id"], report["responder_kind"]
        if responder_id is None:
            return None
        from app.services.issue_responders import answer_redirect

        try:
            redirect = answer_redirect(self._load(), responder_id, kind, report)
        except Exception:
            logger.warning("issue %s: could not tell where an escalation goes", report["id"], exc_info=True)
            return None
        if redirect is None:
            return self.view(responder_id, kind, report)
        return self.view(redirect[0].id, redirect[0].kind, report)

    def reporter(self, report: Mapping[str, Any]) -> dict[str, Any]:
        reporter = {"name": report["reporter_name"]}
        account = {"email": report["reporter_email"], "kind": report["reporter_kind"]}
        if self._people and account["email"] and is_person(account):
            reporter["email"] = account["email"]
        return reporter


def _responder_fields(row: Mapping[str, Any], responders: Responders) -> dict[str, Any]:
    responder = responders.view(row["responder_id"], row["responder_kind"], row)
    if row["held"]:
        return {"responder": None, "answer": {"responder": responder}}
    return {"responder": responder, "answer": None}


def _request_data(row: Mapping[str, Any], responders: Responders) -> dict[str, Any]:
    return {"title": row["title"], "body": row["body"], "reporter": responders.reporter(row)}


def _thread_request_data(row: Mapping[str, Any], responders: Responders, base_url: str) -> dict[str, Any]:
    from app.services.issue_notifier import report_context, report_links

    return {
        **_request_data(row, responders),
        **report_context(row),
        **report_links(row, public_base_url=base_url),
    }


def _answer_data(row: Mapping[str, Any], responders: Responders) -> dict[str, Any]:
    return {
        **_request_data(row, responders),
        "responder": responders.view(row["responder_id"], row["responder_kind"], row),
        "routes_to": responders.routes_to(row),
        "answer_by": row["answer_by"],
    }


def _resolver(report: Mapping[str, Any], responders: Responders) -> dict[str, Any] | None:
    if report["status"] != "resolved":
        return None
    outcome = report["hold_resolved_outcome"]
    if outcome is not None:
        if outcome != OUTCOME_REPORTER_RESOLVED:
            return None
        if report["reply_kind"] is None:
            return {"name": report["reporter_name"], "kind": "reporter", "reporter": True}
        return {
            "name": report["reply_name"],
            "kind": report["reply_kind"],
            "reporter": report["reply_kind"] == "reporter",
        }
    if report["resolved_by"]:
        name = report["resolver_name"] or report["resolved_by"]
        return {"name": name, "kind": "staff", "reporter": bool(report["resolver_is_reporter"])}
    if report["external_resolved_by"]:
        return {"name": report["external_resolved_by"], "kind": "support", "reporter": False}
    if report["external_key"]:
        return {"name": responders.tracker_name(), "kind": "support", "reporter": False}
    return None


def _event_data(
    candidate: Mapping[str, Any],
    report: Mapping[str, Any],
    comments: Mapping[str, Mapping[str, Any]],
    responders: Responders,
    base_url: str,
) -> dict[str, Any] | None:
    kind, data = candidate["kind"], candidate["data"] or {}
    if kind == "comment.created":
        comment = comments.get(str(data.get("comment_id")))
        return None if comment is None or comment["delivered"] else comment_view(comment)
    if kind == "status.changed":
        resolved = data.get("to") == "resolved"
        return {
            "from": data.get("from"),
            "to": data.get("to"),
            "note": report["resolution_note"] if resolved else None,
            "by": _resolver(report, responders) if resolved else None,
        }
    if kind == "responder.changed":
        return {
            "responder": responders.view(data.get("to_responder_id"), data.get("to_responder_kind"), report),
            "move": candidate["move"],
        }
    if kind == "thread.requested":
        return _thread_request_data(report, responders, base_url)
    if kind == "answer.requested" and report["hold_state"] == "answering":
        return _answer_data(report, responders)
    return None


def duplicate_originals(
    connector_id: str, issue_ids: list[str], base_url: str
) -> dict[str, tuple[Any, dict[str, Any]]]:
    found = _repo().duplicate_originals(connector_id, issue_ids)
    return {
        issue_id: (
            row["marked_at"],
            {"number": row["number"], "title": row["title"], "url": report_url(base_url, row["id"])},
        )
        for issue_id, row in found.items()
        if not withheld_from_connectors(row)
    }


def sequence() -> int:
    return int(_repo().assign_positions(SEQUENCE_BATCH))


class CursorExpired(Exception):
    pass


def sequence_backlog() -> int:
    sequenced = 0
    for _ in range(MAINTENANCE_SEQUENCE_ROUNDS):
        batch = sequence()
        sequenced += batch
        if batch < SEQUENCE_BATCH:
            break
    return sequenced


def head_position() -> int:
    sequence_backlog()
    return _repo().feed_bounds()[1]


def record_feed_read(connector_id: str, position: int) -> None:
    _repo().record_feed_read(connector_id, position)


def feed_bounds() -> tuple[int, int]:
    return _repo().feed_bounds()


def read_page(
    connector_id: str, *, after: int, limit: int, base_url: str, responders: Responders
) -> tuple[list[dict[str, Any]], int, bool]:
    repo = _repo()
    backlog = sequence() == SEQUENCE_BATCH
    candidates = repo.feed_candidates(connector_id, after=after, scan=FEED_SCAN_LIMIT)
    reports = repo.feed_reports(sorted({str(c["issue_id"]) for c in candidates}))
    comment_ids = [str((c["data"] or {}).get("comment_id")) for c in candidates if c["kind"] == "comment.created"]
    comments = repo.feed_comments(connector_id, comment_ids)
    events: list[dict[str, Any]] = []
    cursor = after
    for candidate in candidates:
        if len(events) == limit:
            break
        cursor = int(candidate["position"])
        report = reports.get(candidate["issue_id"])
        if report is None or withheld_from_connectors(report):
            continue
        data = _event_data(candidate, report, comments, responders, base_url)
        if data is None:
            continue
        events.append(
            {
                "event_id": candidate["event_id"],
                "type": candidate["kind"],
                "occurred_at": candidate["occurred_at"],
                "report": {"id": report["id"], "number": report["number"], "url": report_url(base_url, report["id"])},
                "thread_ref": None if candidate["kind"] == "thread.requested" else candidate["thread_ref"],
                "data": data,
            }
        )
    resolved = [e for e in events if e["type"] == "status.changed" and e["data"]["to"] == "resolved"]
    originals = duplicate_originals(connector_id, [e["report"]["id"] for e in resolved], base_url)
    for event in resolved:
        found = originals.get(event["report"]["id"])
        if found is not None and event["occurred_at"] >= found[0]:
            event["data"]["duplicate_of"] = dict(found[1])
    if after < repo.feed_bounds()[0]:
        raise CursorExpired
    more = (
        backlog or len(candidates) == FEED_SCAN_LIMIT or (bool(candidates) and cursor < int(candidates[-1]["position"]))
    )
    return events, cursor, more


def thread_requests(connector_id: str, *, base_url: str, responders: Responders) -> tuple[list[dict[str, Any]], bool]:
    sequence_backlog()
    rows = _repo().pending_thread_requests(
        connector_id, limit=THREAD_REQUESTS_MAX + 1, resolved_within_days=RETENTION_DAYS
    )
    requests = [
        {
            "event_id": row["event_id"],
            "occurred_at": row["occurred_at"],
            "report": {
                "id": row["issue_id"],
                "number": row["number"],
                "title": row["title"],
                "status": row["status"],
                "url": report_url(base_url, row["issue_id"]),
            },
            "data": _thread_request_data(row, responders, base_url),
        }
        for row in rows[:THREAD_REQUESTS_MAX]
        if not withheld_from_connectors(row)
    ]
    return requests, len(rows) > THREAD_REQUESTS_MAX


def answer_requests(connector_id: str, *, base_url: str, responders: Responders) -> tuple[list[dict[str, Any]], bool]:
    rows = _repo().pending_answer_requests(connector_id, limit=ANSWER_REQUESTS_MAX + 1)
    requests = [
        {
            "report": {"id": row["issue_id"], "number": row["number"], "url": report_url(base_url, row["issue_id"])},
            "thread_ref": row["thread_ref"],
            "data": _answer_data(row, responders),
        }
        for row in rows[:ANSWER_REQUESTS_MAX]
        if not withheld_from_connectors(row)
    ]
    return requests, len(rows) > ANSWER_REQUESTS_MAX


def links_page(
    connector_id: str, *, after: str | None, limit: int, base_url: str, responders: Responders
) -> tuple[list[dict[str, Any]], str | None]:
    repo = _repo()
    rows = repo.links_page(connector_id, after=after, limit=limit + 1, resolved_within_days=RETENTION_DAYS)
    more = len(rows) > limit
    shown = [row for row in rows[:limit] if not withheld_from_connectors(row)]
    pending = repo.pending_comments(connector_id, [row["issue_id"] for row in shown], limit=PENDING_COMMENTS_MAX)
    entries: list[dict[str, Any]] = []
    for row in shown:
        comments, pending_more = pending.get(row["issue_id"], ([], False))
        entries.append(
            {
                "link_id": row["id"],
                "report": {
                    "id": row["issue_id"],
                    "number": row["number"],
                    "title": row["title"],
                    "status": row["status"],
                    "url": report_url(base_url, row["issue_id"]),
                },
                "thread_ref": row["thread_ref"],
                "role": row["role"],
                **_responder_fields(row, responders),
                "pending_comments": [comment_view(c) for c in comments],
                "pending_more": pending_more,
            }
        )
    return entries, rows[limit - 1]["id"] if more else None


def thread_state(issue_id: str, *, responders: Responders) -> dict[str, Any]:
    state = _repo().thread_state(issue_id)
    return {"status": state["status"], **_responder_fields(state, responders)}


def run_maintenance_job(payload: dict) -> dict:
    sequenced = sequence_backlog()
    return {"sequenced": sequenced, "purged": _repo().purge_events(older_than_days=RETENTION_DAYS)}
