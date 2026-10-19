from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from src.notification_wording import row_body

logger = logging.getLogger(__name__)

MEMORY_CAPTURE_KIND = "memory_capture"
MEMORY_PAGE_URL = "/settings/memory"
REMEMBERED_WINDOW_DAYS = 7


def memory_capture_event_key(user_id: str) -> str:
    return f"{MEMORY_CAPTURE_KIND}:{user_id}"


def _notes(count: int) -> str:
    return f"{count} note" if count == 1 else f"{count} notes"


def recently_applied(note: dict[str, Any], since: datetime) -> bool:
    applied = note.get("auto_applied_at")
    return note.get("status") == "active" and applied is not None and applied >= since


def capture_counts(user_id: str) -> tuple[int, int]:
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_notes_repo

    since = datetime.now(UTC) - timedelta(days=REMEMBERED_WINDOW_DAYS)
    notes = memory_notes_repo().list(reader=MemoryReader.notebook_of_user(user_id))
    remembered = sum(1 for note in notes if recently_applied(note, since))
    waiting = sum(1 for note in notes if note.get("status") == "pending" and note.get("captured_signal_id"))
    return remembered, waiting


def _payload(user_id: str, remembered: int, waiting: int) -> dict[str, Any] | None:
    if remembered:
        from app.instance_config import get_instance_brand_short

        title = f"{get_instance_brand_short()} remembered {_notes(remembered)} about you"
        body = row_body("Undo or edit any of them", f"{waiting} more waiting for you" if waiting else None)
    elif waiting:
        title = f"{_notes(waiting)} about you {'is' if waiting == 1 else 'are'} waiting for you"
        body = row_body("Save or dismiss them")
    else:
        return None
    return {
        "kind": MEMORY_CAPTURE_KIND,
        "title": title,
        "body": body,
        "url": MEMORY_PAGE_URL,
        "event_key": memory_capture_event_key(user_id),
        "target_type": "user",
        "target_id": user_id,
    }


def refresh_memory_capture_notice(user_id: str) -> None:
    try:
        from src.repositories import notifications_inbox_repo

        inbox = notifications_inbox_repo()
        payload = _payload(user_id, *capture_counts(user_id))
        if payload is None:
            inbox.resolve(memory_capture_event_key(user_id), "Nothing left to review")
            return
        inbox.update_open_text(
            MEMORY_CAPTURE_KIND, "user", user_id, title=payload["title"], body=payload["body"], url=payload["url"]
        )
    except Exception:
        logger.warning("memory capture: refreshing the Inbox notice failed for %s", user_id, exc_info=True)


def notify_memory_capture(user_id: str) -> None:
    try:
        from app.notifications import inbox_envelope, publish_notification
        from src.repositories import notifications_inbox_repo

        payload = _payload(user_id, *capture_counts(user_id))
        if payload is None:
            return
        envelope = inbox_envelope(payload)
        if envelope is None:
            return
        if notifications_inbox_repo().upsert_rolling(user_id=user_id, rearm=True, **envelope):
            publish_notification(user_id, payload, inbox=False)
    except Exception:
        logger.warning("memory capture: the Inbox notice failed for %s", user_id, exc_info=True)
