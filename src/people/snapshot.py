from __future__ import annotations

import re
import threading
import time
from typing import Any, Callable

from sqlalchemy import event

TTL_SECONDS = 30.0

_WRITES = re.compile(
    r"^\s*(insert|update|delete|truncate|merge|copy)\b.*\b(users|user_org_attributes|job_descriptions|org_sources|directory_\w+)\b",
    re.I | re.S,
)

_lock = threading.Lock()
_entries: dict[int, dict[str, Any]] = {}
_watched: dict[int, Any] = {}
_generation = 0


def _engine() -> Any | None:
    from src.repositories import directory_repo

    repo = directory_repo()
    return getattr(repo, "_engine", None) or getattr(repo, "engine", None)


def _watch(engine: Any) -> None:
    key = id(engine)
    if _watched.get(key) is engine:
        return

    def on_execute(conn, cursor, statement, parameters, context, executemany):
        if _WRITES.match(statement):
            conn.info["people_snapshot_dirty"] = True
            invalidate()

    def on_commit(conn):
        if conn.info.pop("people_snapshot_dirty", False):
            invalidate()

    event.listen(engine, "before_cursor_execute", on_execute)
    event.listen(engine, "commit", on_commit)
    _watched[key] = engine
    _entries.pop(key, None)


def invalidate() -> None:
    global _generation
    with _lock:
        _generation += 1
        _entries.clear()


def load(name: str, loader: Callable[[], Any]) -> Any:
    engine = _engine()
    if engine is None:
        return loader()
    with _lock:
        _watch(engine)
        entry = _entries.get(id(engine))
        if entry is not None and time.monotonic() - entry["at"] < TTL_SECONDS and name in entry["values"]:
            return entry["values"][name]
        started = _generation
    value = loader()
    with _lock:
        if started == _generation:
            entry = _entries.get(id(engine))
            if entry is None or time.monotonic() - entry["at"] >= TTL_SECONDS:
                entry = _entries[id(engine)] = {"at": time.monotonic(), "values": {}}
            entry["values"][name] = value
    return value
