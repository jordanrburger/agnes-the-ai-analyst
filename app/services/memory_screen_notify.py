from __future__ import annotations

import logging
from typing import Any

from src.notification_wording import row_body

logger = logging.getLogger(__name__)

MEMORY_SCREEN_KIND = "memory_sensitive_archive"
MEMORY_PAGE_URL = "/settings/memory"


def sensitive_archive_event_key(user_id: str, run_id: str) -> str:
    return f"{MEMORY_SCREEN_KIND}:{run_id}:{user_id}"


def sensitive_archive_payload(user_id: str, count: int, run_id: str) -> dict[str, Any]:
    if count == 1:
        title = "A note saved automatically about you was removed"
        body = row_body("It looked sensitive", "You can restore it under Removed on your notes page")
    else:
        title = f"{count} notes saved automatically about you were removed"
        body = row_body("They looked sensitive", "You can restore them under Removed on your notes page")
    return {
        "kind": MEMORY_SCREEN_KIND,
        "title": title,
        "body": body,
        "url": MEMORY_PAGE_URL,
        "event_key": sensitive_archive_event_key(user_id, run_id),
        "target_type": "user",
        "target_id": user_id,
    }


def notify_sensitive_archive(user_id: str, count: int, run_id: str) -> None:
    from app.notifications import publish_notification

    try:
        publish_notification(user_id, sensitive_archive_payload(user_id, count, run_id))
    except Exception:
        logger.warning("sensitive note screen: the Inbox notice failed for %s", user_id, exc_info=True)
