from __future__ import annotations

import logging
from collections.abc import Mapping

from app.notifications import publish_notification
from src.repositories import issue_reports_repo

logger = logging.getLogger(__name__)

KIND = "issue_support_reply"
TITLE_IN_HEADLINE_MAX = 120


def reply_payload(report: dict, *, status: str, external_comment_id: str) -> dict:
    title = " ".join(str(report.get("title") or "").split())
    if len(title) > TITLE_IN_HEADLINE_MAX:
        title = title[: TITLE_IN_HEADLINE_MAX - 1].rstrip() + "\u2026"
    ref = report.get("external_key") or f"#{report['number']}"
    subject = f"{ref} “{title}”" if title else ref
    if status == "awaiting_customer":
        headline = f"Support is waiting for your reply on {subject}"
    else:
        headline = f"Support replied on {subject}"
    return {
        "kind": KIND,
        "title": headline,
        "url": f"/me/issues?report={report['id']}",
        "event_key": f"issue_comment:{report['id']}:{external_comment_id}",
        "target_type": "issue_report",
        "target_id": report["id"],
        "issue_id": report["id"],
        "number": report["number"],
    }


def notify_support_replies(replies: Mapping[str, tuple[str, str]]) -> None:
    for issue_id, (status, external_comment_id) in replies.items():
        try:
            report = issue_reports_repo().get(issue_id)
            if not report or not report.get("created_by"):
                continue
            payload = reply_payload(report, status=status, external_comment_id=external_comment_id)
            publish_notification(report["created_by"], payload)
        except Exception:
            logger.warning("support reply notification dropped for issue %s", issue_id, exc_info=True)
