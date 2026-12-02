from __future__ import annotations

import re
from typing import Any, Literal

Outcome = Literal["ok", "failed", "off", "busy"]

_SWITCHED_OFF = re.compile(r'"detail"\s*:\s*"[a-z_]*disabled"')
_ALREADY_RUNNING = re.compile(r"already_in_progress|already in progress|already running", re.IGNORECASE)


def classify(ok: Any, status: Any, error: Any) -> Outcome:
    if ok is True:
        return "ok"
    text = error if isinstance(error, str) else ""
    if status == 404 and _SWITCHED_OFF.search(text):
        return "off"
    if status == 409 and _ALREADY_RUNNING.search(text):
        return "busy"
    return "failed"


def newest(mine: dict[str, Any], theirs: Any) -> dict[str, Any]:
    merged = dict(mine)
    if not isinstance(theirs, dict):
        return merged
    for name, entry in theirs.items():
        if not isinstance(name, str) or not isinstance(entry, dict):
            continue
        current = merged.get(name)
        if not isinstance(current, dict) or str(entry.get("at") or "") > str(current.get("at") or ""):
            merged[name] = entry
    return merged
