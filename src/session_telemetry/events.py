from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from src.secret_redact import redact_text

KINDS: tuple[str, ...] = ("prompt", "response", "thinking", "tool_call", "tool_result", "usage", "error", "note")
_MAX_COUNT = 2**63 - 1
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


def without_nul(value: Any) -> Any:
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, Mapping):
        return {without_nul(k): without_nul(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [without_nul(v) for v in value]
    return value


def _scrubbed(name: str, value: Any) -> Any:
    if name == "content" and isinstance(value, str):
        return redact_text(value)
    if name == "attrs" and isinstance(value, Mapping) and isinstance(value.get("command"), str):
        return {**value, "command": redact_text(value["command"])}
    return value


def make_event(
    client: str, client_session_id: str, event_key: str, kind: str, occurred_at: datetime, **fields: Any
) -> SessionEvent:
    if kind not in RANK:
        raise ValueError(f"unknown event kind {kind!r}")
    return SessionEvent(
        client=without_nul(client),
        client_session_id=without_nul(client_session_id),
        event_key=without_nul(event_key),
        kind=kind,
        occurred_at=occurred_at,
        rank=RANK[kind],
        **{name: without_nul(_scrubbed(name, value)) for name, value in fields.items()},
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
            parsed = datetime.fromisoformat(value)
        except ValueError:
            parsed = None
        if parsed is not None:
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    if isinstance(fallback_ns, int) and fallback_ns:
        try:
            return datetime.fromtimestamp(fallback_ns / 1e9, UTC)
        except (OverflowError, OSError, ValueError):
            return None
    return None


def as_id(value: Any) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        return without_nul(value) or None
    if isinstance(value, int):
        return str(value)
    return None


def as_text(value: Any) -> str | None:
    if value is None or isinstance(value, str):
        return value
    try:
        return json.dumps(value)
    except (TypeError, ValueError):
        return str(value)


def as_count(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return 0
    return min(max(number, 0), _MAX_COUNT)


def before(at: datetime, milliseconds: Any) -> datetime:
    try:
        return at - timedelta(milliseconds=as_count(milliseconds))
    except OverflowError:
        return at
