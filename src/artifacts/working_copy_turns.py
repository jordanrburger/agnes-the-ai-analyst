from __future__ import annotations

from typing import Any

MD_EDIT_CAP = 30


def turn_spans(revisions: list[dict[str, Any]], cap: int | None = None) -> list[dict[str, Any]]:
    oldest = min((int(row["revision"]) for row in revisions), default=None) if cap and len(revisions) >= cap else None
    by_turn: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in revisions:
        session_id, turn_id = row.get("chat_session_id"), row.get("turn_id")
        if session_id and turn_id:
            by_turn.setdefault((session_id, turn_id), []).append(row)
    spans = []
    for (session_id, turn_id), rows in by_turn.items():
        rows = sorted(rows, key=lambda row: int(row["revision"]))
        numbers = [int(row["revision"]) for row in rows]
        first, last = numbers[0], numbers[-1]
        if all(row.get("before_revision") is not None for row in rows):
            before = int(rows[0]["before_revision"])
            clean = all(
                int(current["before_revision"]) == int(previous["revision"])
                for previous, current in zip(rows, rows[1:])
            )
        else:
            before = first - 1
            clean = last - first + 1 == len(numbers)
        if oldest is not None and first == oldest:
            clean = False
        spans.append(
            {
                "chat_session_id": session_id,
                "turn_id": turn_id,
                "before_revision": before,
                "after_revision": last,
                "clean": clean,
            }
        )
    return sorted(spans, key=lambda span: span["after_revision"])
