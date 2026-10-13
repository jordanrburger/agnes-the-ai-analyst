"""Shorten the long text of a Claude Code transcript so it fits an upload cap.

``agnes push`` uploads a transcript as it is, with token-shaped secrets
redacted. A long session can outgrow the server's per-session cap; instead of
losing that session, the bytes SENT are a compacted copy: every line stays
valid JSON with the same keys and structure, and only long string values are
cut. A cut string ends with a marker that says how many characters were
removed. The local transcript file is never touched.

Never altered: numbers, booleans, nulls, object keys, and the values of the
keys in ``_PROTECTED_KEYS`` (identifiers, timestamps, ``type``, model names and
the whole ``usage`` object), so token and cost accounting, ordering and the
parent/child links between turns survive compaction.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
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


def compact_to_fit(
    payload: bytes,
    max_bytes: int,
    thresholds: Iterable[int] = COMPACT_THRESHOLDS,
) -> bytes | None:
    """The first compaction of *payload* that is at most *max_bytes*, else ``None``.

    *thresholds* are string lengths tried in order, longest first, so the
    least lossy copy that fits wins. Every attempt starts from *payload*, which
    keeps each "characters removed" count exact.
    """
    lines = payload.split(b"\n")
    for limit in thresholds:
        compacted = b"\n".join(compact_line(line, limit) for line in lines)
        if len(compacted) <= max_bytes:
            return compacted
    return None
