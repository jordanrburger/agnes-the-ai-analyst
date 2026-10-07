from __future__ import annotations

import logging
from collections.abc import Mapping

from app.notifications import clip_text, publish_notification
from src.repositories import issue_reports_repo

logger = logging.getLogger(__name__)

_TITLE_MAX = 120


def reply_payload(report: dict, *, external_comment_id: str) -> dict:
    title = clip_text(report.get("title"), _TITLE_MAX)
    ref = report.get("external_key") or f"#{report['number']}"
    subject = f"{ref} “{title}”" if title else ref
    if report.get("status") == "awaiting_customer":
        headline = f"Support is waiting for your reply on {subject}"
    else:
        headline = f"Support replied on {subject}"
    return {
        "kind": "issue_support_reply",
        "title": headline,
        "url": f"/me/issues?report={report['id']}",
        "event_key": f"issue_comment:{report['id']}:{external_comment_id}",
        "target_type": "issue_report",
        "target_id": report["id"],
    }


def notify_support_replies(replies: Mapping[str, str]) -> None:
    for issue_id, external_comment_id in replies.items():
        try:
            report = issue_reports_repo().get(issue_id)
            if not report or not report.get("created_by"):
                continue
            publish_notification(report["created_by"], reply_payload(report, external_comment_id=external_comment_id))
        except Exception:
            logger.warning("support reply notification dropped for issue %s", issue_id, exc_info=True)
