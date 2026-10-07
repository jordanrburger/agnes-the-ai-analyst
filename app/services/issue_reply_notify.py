from __future__ import annotations

import logging
from collections.abc import Sequence

from app.notifications import publish_notification
from src.repositories import issue_reports_repo

logger = logging.getLogger(__name__)

KIND = "issue_support_reply"


def reply_payload(report: dict, comment_id: str) -> dict:
    title = " ".join(str(report.get("title") or "").split())
    ref = report.get("external_key") or f"#{report['number']}"
    subject = f"{ref} “{title}”" if title else ref
    if report.get("status") == "awaiting_customer":
        headline = f"Support is waiting for your reply on {subject}"
    else:
        headline = f"Support replied on {subject}"
    return {
        "kind": KIND,
        "title": headline,
        "url": f"/me/issues?report={report['id']}",
        "event_key": f"issue_comment:{comment_id}",
        "target_type": "issue_report",
        "target_id": report["id"],
        "issue_id": report["id"],
        "number": report["number"],
    }


def notify_support_replies(replies: Sequence[tuple[str, str]]) -> None:
    for issue_id, comment_id in replies:
        try:
            report = issue_reports_repo().get(issue_id)
            if not report or not report.get("created_by"):
                continue
            publish_notification(report["created_by"], reply_payload(report, comment_id))
        except Exception:
            logger.warning("support reply notification dropped for issue %s", issue_id, exc_info=True)
