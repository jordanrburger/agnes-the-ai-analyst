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


def agent_capture_event_key(agent_id: str) -> str:
    return f"{MEMORY_CAPTURE_KIND}:agent:{agent_id}"


def _count(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _waits(count: int) -> str:
    return "is" if count == 1 else "are"


def recently_applied(note: dict[str, Any], since: datetime) -> bool:
    applied = note.get("auto_applied_at")
    return note.get("status") == "active" and applied is not None and applied >= since


def _counts(reader: Any) -> tuple[int, int]:
    from src.repositories import memory_notes_repo

    since = datetime.now(UTC) - timedelta(days=REMEMBERED_WINDOW_DAYS)
    notes = memory_notes_repo().list(reader=reader)
    remembered = sum(1 for note in notes if recently_applied(note, since))
    waiting = sum(1 for note in notes if note.get("status") == "pending" and note.get("captured_signal_id"))
    return remembered, waiting


def capture_counts(user_id: str) -> tuple[int, int]:
    from src.corporate_memory.scope import MemoryReader

    return _counts(MemoryReader.notebook_of_user(user_id))


def _agent_counts(agent: dict[str, Any]) -> tuple[int, int]:
    from src.corporate_memory.scope import MemoryReader

    return _counts(MemoryReader.notebook_of_agent(str(agent["id"])))


def _payload(user_id: str, remembered: int, waiting: int) -> dict[str, Any] | None:
    if remembered:
        from app.instance_config import get_instance_brand_short

        title = f"{get_instance_brand_short()} remembered {_count(remembered, 'note')} about you"
        body = row_body("Undo or edit any of them", f"{waiting} more waiting for you" if waiting else None)
    elif waiting:
        title = f"{_count(waiting, 'note')} about you {_waits(waiting)} waiting for you"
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


def _agent_payload(agent: dict[str, Any], remembered: int, waiting: int) -> dict[str, Any] | None:
    name = str(agent.get("name") or "Your agent")
    review = f"agnes agent memory list {agent.get('slug') or agent['id']}"
    if remembered:
        title = f"{name} learned {_count(remembered, 'lesson')} from its conversations"
        body = row_body(
            "Every caller of the agent gets them",
            f"{waiting} more waiting for you" if waiting else None,
            f"Review them with {review}",
        )
    elif waiting:
        title = f"{_count(waiting, 'lesson')} for {name} {_waits(waiting)} waiting for you"
        body = row_body("Save or dismiss them", f"Review them with {review} --status pending")
    else:
        return None
    agent_id = str(agent["id"])
    return {
        "kind": MEMORY_CAPTURE_KIND,
        "title": title,
        "body": body,
        "url": f"/agents?open={agent_id}",
        "event_key": agent_capture_event_key(agent_id),
        "target_type": "agent",
        "target_id": agent_id,
    }


def _refresh(event_key: str, target_type: str, target_id: str, payload: dict[str, Any] | None) -> None:
    from src.repositories import notifications_inbox_repo

    inbox = notifications_inbox_repo()
    if payload is None:
        inbox.resolve(event_key, "Nothing left to review")
        return
    inbox.update_open_text(
        MEMORY_CAPTURE_KIND, target_type, target_id, title=payload["title"], body=payload["body"], url=payload["url"]
    )


def _announce(owner_user_id: str, payload: dict[str, Any] | None) -> None:
    from app.notifications import inbox_envelope, publish_notification
    from src.repositories import notifications_inbox_repo

    if payload is None:
        return
    envelope = inbox_envelope(payload)
    if envelope is None:
        return
    if notifications_inbox_repo().upsert_rolling(user_id=owner_user_id, rearm=True, **envelope):
        publish_notification(owner_user_id, payload, inbox=False)


def refresh_memory_capture_notice(user_id: str) -> None:
    try:
        _refresh(memory_capture_event_key(user_id), "user", user_id, _payload(user_id, *capture_counts(user_id)))
    except Exception:
        logger.warning("memory capture: refreshing the Inbox notice failed for %s", user_id, exc_info=True)


def refresh_agent_capture_notice(agent: dict[str, Any]) -> None:
    agent_id = str(agent["id"])
    try:
        _refresh(agent_capture_event_key(agent_id), "agent", agent_id, _agent_payload(agent, *_agent_counts(agent)))
    except Exception:
        logger.warning("memory capture: refreshing the Inbox notice failed for agent %s", agent_id, exc_info=True)


def resolve_agent_capture_notice(agent_id: str) -> None:
    try:
        from src.repositories import notifications_inbox_repo

        notifications_inbox_repo().resolve(agent_capture_event_key(agent_id), "The agent was deleted")
    except Exception:
        logger.warning("memory capture: resolving the Inbox notice failed for agent %s", agent_id, exc_info=True)


def notify_memory_capture(user_id: str) -> None:
    try:
        _announce(user_id, _payload(user_id, *capture_counts(user_id)))
    except Exception:
        logger.warning("memory capture: the Inbox notice failed for %s", user_id, exc_info=True)


def notify_agent_capture(agent: dict[str, Any]) -> None:
    try:
        _announce(str(agent["owner_user_id"]), _agent_payload(agent, *_agent_counts(agent)))
    except Exception:
        logger.warning("memory capture: the Inbox notice failed for agent %s", agent.get("id"), exc_info=True)
