from __future__ import annotations

from typing import Any


def turn_spans(revisions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_turn: dict[tuple[str, str], list[int]] = {}
    for row in revisions:
        session_id, turn_id = row.get("chat_session_id"), row.get("turn_id")
        if session_id and turn_id:
            by_turn.setdefault((session_id, turn_id), []).append(int(row["revision"]))
    spans = []
    for (session_id, turn_id), numbers in by_turn.items():
        first, last = min(numbers), max(numbers)
        spans.append(
            {
                "chat_session_id": session_id,
                "turn_id": turn_id,
                "before_revision": first - 1,
                "after_revision": last,
                "clean": last - first + 1 == len(numbers),
            }
        )
    return sorted(spans, key=lambda span: span["after_revision"])
