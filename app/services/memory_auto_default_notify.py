from __future__ import annotations

import logging
from typing import Any

from src.notification_wording import row_body

logger = logging.getLogger(__name__)

MEMORY_AUTO_DEFAULT_KIND = "memory_auto_default"
MEMORY_PAGE_TITLE = "What Agnes remembers about you"
MEMORY_PAGE_URL = "/me/memories"


def memory_auto_default_event_key(agent_id: str) -> str:
    return f"{MEMORY_AUTO_DEFAULT_KIND}:{agent_id}"


def _payload(agent: dict[str, Any]) -> dict[str, Any]:
    agent_id = str(agent["id"])
    return {
        "kind": MEMORY_AUTO_DEFAULT_KIND,
        "title": MEMORY_PAGE_TITLE,
        "body": row_body("Notes now save automatically", "Change it to Ask before saving or Don't remember"),
        "url": MEMORY_PAGE_URL,
        "event_key": memory_auto_default_event_key(agent_id),
        "target_type": "agent",
        "target_id": agent_id,
    }


def notify_memory_auto_default(agent: dict[str, Any]) -> None:
    if agent.get("memory_auto_notice_at") is None:
        return
    try:
        from app.notifications import publish_notification
        from src.repositories import agents_repo

        if agent.get("memory_write_mode") == "auto":
            publish_notification(str(agent["owner_user_id"]), _payload(agent))
        agents_repo().clear_memory_auto_notice(str(agent["id"]))
    except Exception:
        logger.warning("memory auto default: notice failed for agent %s", agent.get("id"), exc_info=True)
