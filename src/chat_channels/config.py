from __future__ import annotations

from typing import Any

DEFAULT_MAX_MEMBERS = 50
DEFAULT_MAX_OPEN_THREADS = 30
DEFAULT_TURN_LEASE_SECONDS = 900
DEFAULT_MESSAGE_MAX_CHARS = 8000
DEFAULT_MAX_SCOPE_ITEMS = 500
CHANNEL_NAME_MAX_CHARS = 120
THREAD_TITLE_MAX_CHARS = 120
DESCRIPTION_MAX_CHARS = 2000
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200


def _positive_int(value: Any, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if number > 0 else default


def _setting(key: str, default: int) -> int:
    from app.instance_config import get_value

    return _positive_int(get_value("chat_channels", key, default=None), default)


def channels_enabled() -> bool:
    from app.switches import switch_value

    if not bool(switch_value("chat_channels")):
        return False
    from app.chat.agent_conversations import conversations_enabled

    return conversations_enabled()


def max_members() -> int:
    return _setting("max_members", DEFAULT_MAX_MEMBERS)


def max_open_threads() -> int:
    return _setting("max_open_threads", DEFAULT_MAX_OPEN_THREADS)


def turn_lease_seconds() -> int:
    return _setting("turn_lease_seconds", DEFAULT_TURN_LEASE_SECONDS)


def message_max_chars() -> int:
    return _setting("message_max_chars", DEFAULT_MESSAGE_MAX_CHARS)


def max_scope_items() -> int:
    return _setting("max_scope_items", DEFAULT_MAX_SCOPE_ITEMS)


def normalize_name(raw: str) -> str:
    return " ".join(str(raw).split())[:CHANNEL_NAME_MAX_CHARS]


def normalize_title(raw: str) -> str:
    return " ".join(str(raw).split())[:THREAD_TITLE_MAX_CHARS]
