from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

logger = logging.getLogger(__name__)

FRAME_TYPE = "voice_call"


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def presence_payload(call: dict, agent: dict) -> dict[str, Any]:
    return {
        "type": FRAME_TYPE,
        "call_id": call.get("id"),
        "agent_id": call.get("agent_id") or agent.get("id"),
        "agent_slug": agent.get("slug"),
        "channel": call.get("channel"),
        "state": call.get("state"),
        "connected_at": _iso(call.get("connected_at")),
        "end_reason": call.get("end_reason"),
        "chat_session_id": call.get("chat_session_id"),
        "at": datetime.now(UTC).isoformat(),
    }


def publish_presence(user: dict, call: dict, agent: dict) -> None:
    try:
        payload = presence_payload(call, agent)
    except Exception:
        logger.warning("voice presence: could not build the frame", exc_info=True)
        return
    try:
        from app.chat.session_status import status_channel
        from app.coordination.factory import coordination

        coordination().publish(status_channel(str(user["email"])), json.dumps(payload))
    except Exception:
        logger.warning("voice presence: status frame for call %s dropped", payload.get("call_id"), exc_info=True)
    try:
        from app.notifications import publish_notification

        publish_notification(str(user["id"]), payload, inbox=False)
    except Exception:
        logger.warning("voice presence: notification for call %s dropped", payload.get("call_id"), exc_info=True)
