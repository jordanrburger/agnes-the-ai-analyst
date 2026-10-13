from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from app.notifications import clip_text, publish_notification
from src.models.issue_reports import issue_ref
from src.notification_wording import row_body
from src.repositories import issue_reports_repo

logger = logging.getLogger(__name__)

_TITLE_MAX = 120
_AWAITING = "Support is waiting for you"
_TRANSITION_EVENTS = {
    "replies_closed": "Replies closed",
    "resolved": "Resolved",
    "awaiting_customer": _AWAITING,
}


def _payload(report: dict, event: str, event_key: str) -> dict:
    return {
        "kind": "issue_support_reply",
        "title": clip_text(report.get("title"), _TITLE_MAX) or "Issue",
        "body": row_body(event, issue_ref(report)),
        "url": f"/me/issues?report={report['id']}",
        "event_key": event_key,
        "target_type": "issue_report",
        "target_id": report["id"],
    }


def reply_payload(report: dict, *, external_comment_id: str) -> dict:
    event = _AWAITING if report.get("status") == "awaiting_customer" else "Support replied"
    return _payload(report, event, f"issue_comment:{report['id']}:{external_comment_id}")


def report_transition(before: Mapping[str, Any], after: Mapping[str, Any]) -> str | None:
    if after["replies_closed"] and not before["replies_closed"]:
        return "replies_closed"
    if after["status"] != before["status"] and after["status"] in _TRANSITION_EVENTS:
        return after["status"]
    return None


def record_report_update(updates: dict[str, dict[str, Any]], issue_id: str, result: Mapping[str, Any]) -> None:
    entry = updates.setdefault(issue_id, {"before": result["previous"], "reply": None})
    entry["after"] = result["current"]
    entry["reply"] = result["last_new_support_comment_id"] or entry["reply"]


def notify_report_updates(updates: Mapping[str, Mapping[str, Any]]) -> None:
    for issue_id, update in updates.items():
        try:
            transition = report_transition(update["before"], update["after"])
            if not transition and not update["reply"]:
                continue
            report = issue_reports_repo().get(issue_id)
            if not report or not report.get("created_by"):
                continue
            payload = (
                _payload(
                    report,
                    _TRANSITION_EVENTS[transition],
                    f"issue_transition:{report['id']}:{transition}:{update['after']['changed_at'].isoformat()}",
                )
                if transition
                else reply_payload(report, external_comment_id=update["reply"])
            )
            publish_notification(report["created_by"], payload)
        except Exception:
            logger.warning("issue report notification dropped for issue %s", issue_id, exc_info=True)
