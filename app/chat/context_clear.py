from __future__ import annotations

from collections.abc import Sequence
from typing import Any

CLEAR_COMMAND = "/clear"
CONTEXT_CLEARED = "context_cleared"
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


def is_clear_command(text: Any) -> bool:
    return isinstance(text, str) and text.strip() == CLEAR_COMMAND and clear_command_enabled()


def marker_parts() -> list[dict]:
    return [{"type": CONTEXT_CLEARED}]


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
