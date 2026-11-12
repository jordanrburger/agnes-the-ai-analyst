from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from typing import Any

COMPACT_THRESHOLDS = (4000, 1000, 250)

_PROTECTED_KEYS = frozenset(
    {
        "id",
        "uuid",
        "parentUuid",
        "sessionId",
        "requestId",
        "tool_use_id",
        "toolUseID",
        "timestamp",
        "type",
        "subtype",
        "role",
        "name",
        "model",
        "stop_reason",
        "usage",
    }
)


def _cut(value: str, limit: int) -> str:
    removed = len(value) - limit
    marker = f"… [{removed} characters removed]"
    if removed <= len(marker):
        return value
    return value[:limit] + marker


def _shrink(node: Any, limit: int) -> Any:
    if isinstance(node, str):
        return _cut(node, limit)
    if isinstance(node, list):
        items = [_shrink(item, limit) for item in node]
        return items if any(new is not old for new, old in zip(items, node)) else node
    if isinstance(node, dict):
        out: dict[str, Any] = {}
        changed = False
        for key, value in node.items():
            new = value if key in _PROTECTED_KEYS else _shrink(value, limit)
            changed = changed or new is not value
            out[key] = new
        return out if changed else node
    return node


def _dump(entry: Any) -> bytes:
    text = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError:
        return json.dumps(entry, ensure_ascii=True, separators=(",", ":")).encode("ascii")


def compact_line(line: bytes, limit: int) -> bytes:
    if len(line) <= limit:
        return line
    try:
        entry = json.loads(line)
    except (ValueError, RecursionError):
        return line
    try:
        shrunk = _shrink(entry, limit)
    except RecursionError:
        return line
    return line if shrunk is entry else _dump(shrunk)


def compactions(
    payload: bytes,
    max_bytes: int,
    thresholds: Iterable[int] = COMPACT_THRESHOLDS,
) -> Iterator[bytes]:
    lines = payload.split(b"\n")
    for limit in thresholds:
        compacted = b"\n".join(compact_line(line, limit) for line in lines)
        if len(compacted) <= max_bytes:
            yield compacted


def compact_to_fit(
    payload: bytes,
    max_bytes: int,
    thresholds: Iterable[int] = COMPACT_THRESHOLDS,
) -> bytes | None:
    return next(compactions(payload, max_bytes, thresholds), None)
