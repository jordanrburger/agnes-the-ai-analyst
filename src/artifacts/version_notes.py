from __future__ import annotations

from typing import Any


def _quote(text: str, limit: int = 40) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def edit_note(changes: list[dict[str, str]], formatting: int, *, agnes: bool) -> str:
    prefix = "Edited with Agnes" if agnes else "Edited"
    if len(changes) == 1 and not formatting and changes[0]["old"] and changes[0]["new"]:
        return f"{prefix}: {_quote(changes[0]['old'])} → {_quote(changes[0]['new'])}"
    total = len(changes) + formatting
    if total == 0:
        return prefix
    if not changes:
        return f"{prefix}: {total} formatting change{'' if total == 1 else 's'}"
    return f"{prefix}: {total} change{'' if total == 1 else 's'}"


def authored_by_agnes(revisions: list[dict[str, Any]]) -> bool:
    edits = [r for r in revisions if not r.get("restored_from") and int(r.get("revision") or 0) > 0]
    return bool(edits) and all(r.get("chat_session_id") or r.get("turn_id") for r in edits)
