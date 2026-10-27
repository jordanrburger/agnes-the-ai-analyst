from __future__ import annotations

import re

CAPABILITY_REFUSAL_CODE = "channel_capability_not_allowed"

CHANNEL_CAPABILITIES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("POST", re.compile(r"^/api/query$")),
    ("GET", re.compile(r"^/api/v2/catalog$")),
    ("GET", re.compile(r"^/api/v2/schema/[^/]+$")),
    ("GET", re.compile(r"^/api/v2/sample/[^/]+$")),
    ("GET", re.compile(r"^/api/metrics$")),
    ("GET", re.compile(r"^/api/metrics/.+$")),
    ("GET", re.compile(r"^/api/documentation$")),
    ("GET", re.compile(r"^/api/documentation/api-reference$")),
    ("GET", re.compile(r"^/api/documentation/[^/]+$")),
    ("GET", re.compile(r"^/api/collections$")),
    ("GET", re.compile(r"^/api/collections/search$")),
    ("GET", re.compile(r"^/api/collections/[^/]+$")),
    ("GET", re.compile(r"^/api/collections/[^/]+/files$")),
    ("GET", re.compile(r"^/api/collections/[^/]+/files/[^/]+/preview$")),
    ("GET", re.compile(r"^/api/v1/channel-seat/context$")),
    ("GET", re.compile(r"^/api/v1/channel-seat/context/[^/]+$")),
    ("POST", re.compile(r"^/api/v1/channel-seat/context/[^/]+/call$")),
    ("GET", re.compile(r"^/api/v1/channel-seat/collab/changes$")),
    ("GET", re.compile(r"^/api/v1/channel-seat/collab/events$")),
    ("GET", re.compile(r"^/api/v1/channel-seat/collab/requests$")),
    ("GET", re.compile(r"^/api/v1/channel-seat/collab/member-sessions/[^/]+$")),
    ("GET", re.compile(r"^/api/v1/channel-seat/collab/artifact$")),
    ("POST", re.compile(r"^/api/v1/channel-seat/collab/artifact$")),
    ("PUT", re.compile(r"^/api/v1/channel-seat/collab/artifact$")),
    ("POST", re.compile(r"^/api/v1/channel-seat/collab/post-to-main$")),
    ("POST", re.compile(r"^/api/v1/channel-seat/collab/message-session$")),
    ("POST", re.compile(r"^/api/v1/channel-seat/collab/requests$")),
    ("POST", re.compile(r"^/api/v1/channel-seat/collab/requests/[^/]+/done$")),
)

CHANNEL_TICKET_SCOPES = frozenset({"main", "llm", "kai_mcp", "kai_otlp"})
CHANNEL_ENGINE_PROVIDERS = frozenset({"docker", "kai-agent"})


def channel_capability_allowed(method: str, path: str) -> bool:
    verb = (method or "").upper()
    return any(verb == allowed and pattern.fullmatch(path) for allowed, pattern in CHANNEL_CAPABILITIES)
