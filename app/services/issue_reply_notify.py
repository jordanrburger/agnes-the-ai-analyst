from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any
from uuid import uuid4

from app.notifications import clip_text, publish_notification
from src.models.issue_reports import issue_ref
from src.notification_wording import row_body
from src.repositories import issue_reports_repo

logger = logging.getLogger(__name__)

_TITLE_MAX = 120
_AWAITING = "Waiting for your reply"
TRANSITION_EVENTS = {
    "replies_closed": "Replies closed",
    "resolved": "Resolved",
    "awaiting_customer": _AWAITING,
}
FOLLOW_UP_EVENT = "Ticket closed. A reply opens a follow-up ticket"


PARTICIPANT_KIND = "issue_participant"
AWAITING_KIND = "issue_awaiting_reply"
ADDED_EVENT = "You were added to this report"
STAFF_REPLY_EVENT = "New reply"
REPLIED = "Replied"
NO_LONGER_WAITING = "No longer waiting"
LEFT_REPORT = "No longer on this report"


def _payload(report: dict, event: str, event_key: str, *, awaiting: bool = False) -> dict:
    return {
        "kind": AWAITING_KIND if awaiting else "issue_support_reply",
        "title": clip_text(report.get("title"), _TITLE_MAX) or "Issue",
        "body": row_body(event, issue_ref(report)),
        "url": f"/me/issues?report={report['id']}",
        "event_key": event_key,
        "target_type": "issue_report",
        "target_id": report["id"],
    }


def _for_participant(payload: dict, report: dict) -> dict:
    kind = AWAITING_KIND if payload["kind"] == AWAITING_KIND else PARTICIPANT_KIND
    return {**payload, "kind": kind, "url": f"/me/issues?scope=shared&report={report['id']}"}


def _participants(report: dict) -> list[str]:
    from src.issue_participants import may_see, participants_on

    if not participants_on():
        return []
    people = issue_reports_repo().list_participants(report["id"])
    return [p["user_id"] for p in people if p.get("active") and may_see(report, p["user_id"])]


def _waits_on(user_id: str, issue_id: str) -> bool:
    from src.repositories import notifications_inbox_repo

    return (user_id, issue_id) in notifications_inbox_repo().open_target_pairs(AWAITING_KIND, "issue_report")


def notify_participant_added(report: dict, user_id: str) -> None:
    try:
        payload = _payload(report, ADDED_EVENT, f"issue_participant:{report['id']}:{user_id}:{uuid4().hex[:8]}")
        publish_notification(user_id, _for_participant(payload, report))
        if report.get("status") == "awaiting_customer" and not _waits_on(user_id, report["id"]):
            waiting = _transition_payload(report, "awaiting_customer", report["updated_at"])
            publish_notification(user_id, _for_participant(waiting, report), reopen=True)
    except Exception:
        logger.warning("participant notification dropped for issue %s", report.get("id"), exc_info=True)


def reply_payload(report: dict, *, external_comment_id: str) -> dict:
    awaiting = report.get("status") == "awaiting_customer"
    event = _AWAITING if awaiting else "Support replied"
    return _payload(report, event, f"issue_comment:{report['id']}:{external_comment_id}", awaiting=awaiting)


def report_transition(before: Mapping[str, Any], after: Mapping[str, Any]) -> str | None:
    if after["replies_closed"] and not before["replies_closed"]:
        return "replies_closed"
    if after["status"] != before["status"] and after["status"] in TRANSITION_EVENTS:
        return after["status"]
    return None


def record_report_update(updates: dict[str, dict[str, Any]], issue_id: str, result: Mapping[str, Any]) -> None:
    entry = updates.setdefault(issue_id, {"before": result["previous"], "reply": None})
    entry["after"] = result["current"]
    entry["reply"] = result["last_new_support_comment_id"] or entry["reply"]


def _transition_event(report: dict, transition: str) -> str:
    if transition == "replies_closed":
        from app.services.support_sender import follow_up_on
        from src.repositories.issue_reports_pg import takes_replies

        if takes_replies(closed=True, external_key=report.get("external_key"), follow_up=follow_up_on()):
            return FOLLOW_UP_EVENT
    return TRANSITION_EVENTS[transition]


def _transition_payload(report: dict, transition: str, changed_at: datetime) -> dict:
    key = f"issue_transition:{report['id']}:{transition}:{changed_at.isoformat()}"
    awaiting = transition == "awaiting_customer"
    return _payload(report, _transition_event(report, transition), key, awaiting=awaiting)


def _publish(report: dict, payload: dict, *, skip: str | None = None) -> None:
    if report["created_by"] != skip:
        publish_notification(report["created_by"], payload)
    for participant in _participants(report):
        if participant != skip:
            publish_notification(participant, _for_participant(payload, report))


def _notify(report: dict, build: Callable[[], dict], *, skip: str | None) -> None:
    try:
        if report.get("created_by"):
            _publish(report, build(), skip=skip)
    except Exception:
        logger.warning("issue report notification dropped for issue %s", report.get("id"), exc_info=True)


def notify_awaiting(report: dict, *, actor_id: str | None) -> None:
    _notify(report, lambda: _transition_payload(report, "awaiting_customer", report["updated_at"]), skip=actor_id)


def clear_awaiting(issue_id: str, resolution: str, *, user_id: str | None = None) -> None:
    from app.notifications import resolve_target_notifications

    resolve_target_notifications(AWAITING_KIND, "issue_report", issue_id, resolution, user_id=user_id)


def notify_staff_reply(report: dict, comment: Mapping[str, Any]) -> None:
    _notify(
        report,
        lambda: _payload(report, STAFF_REPLY_EVENT, f"issue_comment:{report['id']}:{comment['id']}"),
        skip=comment.get("author_id"),
    )


def notify_resolved(report: dict, *, actor_id: str | None) -> None:
    clear_awaiting(report["id"], TRANSITION_EVENTS["resolved"])
    _notify(
        report,
        lambda: _transition_payload(report, "resolved", report.get("resolved_at") or report["updated_at"]),
        skip=actor_id,
    )


def notify_report_updates(updates: Mapping[str, Mapping[str, Any]]) -> None:
    for issue_id, update in updates.items():
        try:
            if update["before"]["status"] == "awaiting_customer" and update["after"]["status"] != "awaiting_customer":
                resolved = update["after"]["status"] == "resolved"
                clear_awaiting(issue_id, TRANSITION_EVENTS["resolved"] if resolved else NO_LONGER_WAITING)
            transition = report_transition(update["before"], update["after"])
            if not transition and not update["reply"]:
                continue
            report = issue_reports_repo().get(issue_id)
            if not report or not report.get("created_by"):
                continue
            payload = (
                _transition_payload(report, transition, update["after"]["changed_at"])
                if transition
                else reply_payload(report, external_comment_id=update["reply"])
            )
            _publish(report, payload)
        except Exception:
            logger.warning("issue report notification dropped for issue %s", issue_id, exc_info=True)


def notify_participants_joined(joined: list[tuple[str, str]]) -> None:
    repo = issue_reports_repo()
    for issue_id, user_id in dict.fromkeys(joined):
        report = repo.get(issue_id)
        if report and repo.is_participant(issue_id, user_id):
            notify_participant_added(report, user_id)
