from __future__ import annotations

import logging
import re
import threading
import time
from typing import Any, Callable

from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.pool import Pool

logger = logging.getLogger(__name__)

TTL_SECONDS = 30.0
GENERATION_KEY = "people:snapshot:gen"
GENERATION_TTL_SECONDS = 30 * 24 * 3600
COMMITTED_FLAG = "people_snapshot_committed"

_WRITES = re.compile(
    r"^\s*(insert|update|delete|truncate|merge|copy)\b.*\b(users|user_org_attributes|job_descriptions|org_sources|directory_\w+)\b",
    re.I | re.S,
)

_lock = threading.Lock()
_entries: dict[int, dict[str, Any]] = {}
_generation = 0


def _engine() -> Any | None:
    from src.repositories import directory_repo

    repo = directory_repo()
    return getattr(repo, "_engine", None) or getattr(repo, "engine", None)


def _shared_generation() -> int | None:
    try:
        from app.coordination import coordination

        return coordination().incr(GENERATION_KEY, amount=0, ttl_s=GENERATION_TTL_SECONDS)
    except Exception:
        logger.warning("people snapshot generation unavailable; reading uncached", exc_info=True)
        return None


def _bump_shared_generation() -> None:
    try:
        from app.coordination import coordination

        coordination().incr(GENERATION_KEY, ttl_s=GENERATION_TTL_SECONDS)
    except Exception:
        logger.warning("people snapshot generation bump failed; other processes expire by TTL", exc_info=True)


def _on_execute(conn, cursor, statement, parameters, context, executemany):
    if _WRITES.match(statement):
        conn.info["people_snapshot_dirty"] = True
        invalidate()


def _on_commit(conn):
    if conn.info.pop("people_snapshot_dirty", False):
        invalidate()
        _bump_shared_generation()
        conn.info[COMMITTED_FLAG] = True


def _live_info(conn) -> dict | None:
    if getattr(conn, "invalidated", False) or getattr(conn, "closed", False):
        return None
    try:
        return conn.info
    except Exception:
        return None


def _on_rollback(conn):
    info = _live_info(conn)
    if info is not None:
        info.pop("people_snapshot_dirty", None)


def _after_commit_landed(info: dict) -> None:
    if info.pop(COMMITTED_FLAG, False):
        invalidate()
        _bump_shared_generation()


def _on_begin(conn):
    info = _live_info(conn)
    if info is not None:
        _after_commit_landed(info)


def _on_checkin(dbapi_connection, connection_record):
    if connection_record is not None:
        _after_commit_landed(connection_record.info)


event.listen(Engine, "before_cursor_execute", _on_execute)
event.listen(Engine, "commit", _on_commit)
event.listen(Engine, "rollback", _on_rollback)
event.listen(Engine, "begin", _on_begin)
event.listen(Pool, "checkin", _on_checkin)


def invalidate() -> None:
    global _generation
    with _lock:
        _generation += 1
        _entries.clear()


def load(name: str, loader: Callable[[], Any]) -> Any:
    engine = _engine()
    if engine is None:
        return loader()
    shared = _shared_generation()
    if shared is None:
        return loader()
    with _lock:
        entry = _entries.get(id(engine))
        if entry is not None and (
            entry["engine"] is not engine or entry["shared"] != shared or time.monotonic() - entry["at"] >= TTL_SECONDS
        ):
            _entries.pop(id(engine), None)
            entry = None
        if entry is not None and name in entry["values"]:
            return entry["values"][name]
        started = _generation
    value = loader()
    with _lock:
        if started == _generation:
            entry = _entries.get(id(engine))
            if entry is None or entry["shared"] != shared:
                entry = _entries[id(engine)] = {
                    "engine": engine,
                    "at": time.monotonic(),
                    "shared": shared,
                    "values": {},
                }
            entry["values"][name] = value
    return value
