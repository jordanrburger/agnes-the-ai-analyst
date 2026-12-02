from __future__ import annotations

from collections.abc import Sequence
from typing import Any

CLEAR_COMMAND = "/clear"
CONTEXT_CLEARED = "context_cleared"
CONTINUED_FROM = "continued_from"
LENGTH_LIMIT = "length_limit"
TURN_RUNNING_MESSAGE = "Wait for the answer to finish, or stop it, before you clear the context."
OWNED_ELSEWHERE_MESSAGE = "This conversation is running on another server right now. Try again in a moment."
RESTART_FAILED_MESSAGE = (
    "The conversation's sandbox could not be restarted, so nothing was cleared. Try again in a moment."
)


class ContextClearRefused(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def clear_command_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("chat_clear_command"))


def clear_allowed(profile: str | None) -> bool:
    from app.chat.profiles import WORKFLOW_DESIGNER_SLUG

    return profile == WORKFLOW_DESIGNER_SLUG or clear_command_enabled()


def is_clear_text(text: Any) -> bool:
    return isinstance(text, str) and text.strip() == CLEAR_COMMAND


def is_clear_command(text: Any, profile: str | None = None) -> bool:
    return is_clear_text(text) and clear_allowed(profile)


def marker_parts(reason: str | None = None) -> list[dict]:
    if reason:
        return [{"type": CONTEXT_CLEARED, "reason": reason}]
    return [{"type": CONTEXT_CLEARED}]


def continued_marker_parts(*, source_session_id: str, source_message_id: str, source_title: str, at: str) -> list[dict]:
    return [
        {
            "type": CONTINUED_FROM,
            "source_session_id": source_session_id,
            "source_message_id": source_message_id,
            "source_title": source_title,
            "at": at,
        }
    ]


def clear_reason(message: Any) -> str | None:
    parts = getattr(message, "parts", None)
    if not isinstance(parts, list):
        return None
    for part in parts:
        if isinstance(part, dict) and part.get("type") == CONTEXT_CLEARED:
            reason = part.get("reason")
            return reason if isinstance(reason, str) and reason else None
    return None


def is_context_cleared(message: Any) -> bool:
    if getattr(message, "role", None) != "system":
        return False
    parts = getattr(message, "parts", None)
    return isinstance(parts, list) and any(isinstance(p, dict) and p.get("type") == CONTEXT_CLEARED for p in parts)


def since_last_clear(messages: Sequence[Any]) -> list[Any]:
    for index in range(len(messages) - 1, -1, -1):
        if is_context_cleared(messages[index]):
            return list(messages[index + 1 :])
    return list(messages)


def cleared_frame(message: Any) -> dict:
    created_at = getattr(message, "created_at", None)
    return {
        "type": "context_cleared",
        "message_id": getattr(message, "id", None),
        "created_at": created_at.isoformat() if created_at is not None else None,
        "sender_email": getattr(message, "sender_email", None),
        "client_msg_id": getattr(message, "client_msg_id", None),
        "reason": clear_reason(message),
    }


def builtin_commands() -> list[dict]:
    if not clear_command_enabled():
        return []
    return [
        {
            "name": CLEAR_COMMAND.lstrip("/"),
            "description": "Clear the conversation: the agent starts afresh and earlier messages are hidden",
            "source": "builtin",
        }
    ]
