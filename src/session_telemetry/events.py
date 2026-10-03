from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

KINDS: tuple[str, ...] = ("prompt", "response", "thinking", "tool_call", "tool_result", "usage", "error", "note")
RANK: dict[str, int] = {
    "prompt": 0,
    "usage": 1,
    "thinking": 2,
    "response": 2,
    "tool_call": 3,
    "tool_result": 4,
    "error": 5,
    "note": 5,
}


@dataclass(frozen=True)
class SessionEvent:
    client: str
    client_session_id: str
    event_key: str
    kind: str
    occurred_at: datetime
    rank: int
    seq: int = 0
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    agent: str | None = None
    tool_name: str | None = None
    ref: str | None = None
    is_error: bool | None = None
    attrs: Mapping[str, Any] = field(default_factory=dict)
    content: str | None = None


def make_event(
    client: str, client_session_id: str, event_key: str, kind: str, occurred_at: datetime, **fields: Any
) -> SessionEvent:
    if kind not in RANK:
        raise ValueError(f"unknown event kind {kind!r}")
    return SessionEvent(
        client=client,
        client_session_id=client_session_id,
        event_key=event_key,
        kind=kind,
        occurred_at=occurred_at,
        rank=RANK[kind],
        **fields,
    )


def usage_key(
    request_id: str | None, model: str | None, counts: tuple[int, int, int, int], occurred_at: datetime
) -> str:
    if request_id:
        return f"u:{request_id}"
    material = "|".join([model or "", *map(str, counts), occurred_at.isoformat()])
    return "u:h:" + hashlib.sha256(material.encode()).hexdigest()[:32]


def parse_time(value: str | None, fallback_ns: int | None = None) -> datetime | None:
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            parsed = None
        if parsed is not None:
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    if fallback_ns:
        return datetime.fromtimestamp(fallback_ns / 1e9, UTC)
    return None
