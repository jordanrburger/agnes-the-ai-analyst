from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

MAX_LINK_LENGTH = 2048


@dataclass(frozen=True)
class LinkAdapter:
    tool_names: frozenset[str]
    field: str
    host_suffix: str


ADAPTERS: tuple[LinkAdapter, ...] = (
    LinkAdapter(
        tool_names=frozenset({"create_issue", "save_issue", "linear_create_issue"}),
        field="url",
        host_suffix="linear.app",
    ),
    LinkAdapter(
        tool_names=frozenset({"slack_send_message", "slack_post_message", "chat_post_message"}),
        field="permalink",
        host_suffix="slack.com",
    ),
)


def _clean(value: str) -> bool:
    return all(32 < ord(ch) < 127 and ch != "\\" for ch in value)


def validated_url(value: Any, host_suffix: str) -> str | None:
    if not isinstance(value, str) or not value or len(value) > MAX_LINK_LENGTH or not _clean(value):
        return None
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host or port is not None:
        return None
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        return None
    if host != host_suffix and not host.endswith("." + host_suffix):
        return None
    return value


def external_link(tool_name: str, structured: Any) -> str | None:
    if not isinstance(structured, dict):
        return None
    for adapter in ADAPTERS:
        if tool_name in adapter.tool_names:
            return validated_url(structured.get(adapter.field), adapter.host_suffix)
    return None
