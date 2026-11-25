from __future__ import annotations

from typing import Any


def _quote(text: str, limit: int = 40) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


_EDGE = ".,;:!?…"
_SOFT_EDGE = ",;:"
LISTED = 3


def narrowed(old: str, new: str) -> tuple[str, str]:
    a, b = old.split(), new.split()
    start = 0
    while start < min(len(a), len(b)) and a[start] == b[start]:
        start += 1
    end = 0
    while end < min(len(a), len(b)) - start and a[len(a) - 1 - end] == b[len(b) - 1 - end]:
        end += 1
    return tidied(" ".join(a[start : len(a) - end]), " ".join(b[start : len(b) - end]))


def tidied(old: str, new: str) -> tuple[str, str]:
    old, new = old.strip(), new.strip()
    if old and new:
        while old and new and old[-1] == new[-1] and old[-1] in _EDGE:
            old, new = old[:-1].rstrip(), new[:-1].rstrip()
        while old and new and old[0] == new[0] and old[0] in _EDGE:
            old, new = old[1:].lstrip(), new[1:].lstrip()
        return old, new
    return old.lstrip(_EDGE).rstrip(_SOFT_EDGE).strip(), new.lstrip(_EDGE).rstrip(_SOFT_EDGE).strip()


def change_phrase(old: str, new: str) -> str:
    old, new = narrowed(old, new)
    if old and new:
        return f"changed “{_quote(old)}” to “{_quote(new)}”"
    if new:
        return f"added “{_quote(new)}”"
    if old:
        return f"removed “{_quote(old)}”"
    return ""


def _counted(total: int, noun: str = "change") -> str:
    return f"{total} {noun}{'' if total == 1 else 's'}"


def edit_note(changes: list[dict[str, str]], formatting: int, *, agnes: bool) -> str:
    prefix = "Edited with Agnes" if agnes else "Edited"
    if not changes:
        return f"{prefix}: {_counted(formatting, 'formatting change')}" if formatting else prefix
    total = len(changes) + formatting
    said = (change_phrase(c.get("old") or "", c.get("new") or "") for c in changes)
    phrases = [phrase for phrase in said if phrase][:LISTED]
    if not phrases:
        return f"{prefix}: {_counted(total)}"
    more = total - len(phrases)
    return f"{prefix}: {'; '.join(phrases)}{f'; and {more} more' if more else ''}"


def authored_by_agnes(revisions: list[dict[str, Any]]) -> bool:
    edits = [
        r
        for r in revisions
        if not r.get("restored_from") and not (r.get("receipt") or {}).get("undid") and int(r.get("revision") or 0) > 0
    ]
    return bool(edits) and all(r.get("chat_session_id") or r.get("turn_id") for r in edits)
