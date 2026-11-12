from __future__ import annotations

import threading
from collections import OrderedDict
from datetime import UTC, datetime, timedelta

from src.sharepoint_access.predicate import ReadableSets, readable_sp_sets
from src.sharepoint_access.settings import access_settings

INVALIDATE_CHANNEL = "sp-readability-invalidate"
MAX_ENTRY_AGE = timedelta(seconds=60)
MAX_ENTRIES = 2048

_lock = threading.Lock()
_entries: OrderedDict[tuple[str, int], tuple[datetime, ReadableSets]] = OrderedDict()


def _valid_until(now: datetime, sets: ReadableSets) -> datetime:
    bound = now + MAX_ENTRY_AGE
    return bound if sets.expires_at is None else min(bound, sets.expires_at)


def readable_sets_for(user_id: str | None) -> ReadableSets:
    if user_id is None:
        return readable_sp_sets(None, None)
    now = datetime.now(UTC)
    key = (user_id, access_settings().max_age_hours)
    with _lock:
        cached = _entries.get(key)
        if cached is not None and cached[0] > now:
            _entries.move_to_end(key)
            return cached[1]
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        sets = readable_sp_sets(conn, user_id, now=now)
    with _lock:
        _entries[key] = (_valid_until(now, sets), sets)
        _entries.move_to_end(key)
        while len(_entries) > MAX_ENTRIES:
            _entries.popitem(last=False)
    return sets


def invalidate() -> None:
    with _lock:
        _entries.clear()
    from src.sharepoint_access import source_scopes

    source_scopes.invalidate()


def publish_invalidation() -> None:
    invalidate()
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination

    try:
        coordination().publish(INVALIDATE_CHANNEL, "1")
    except CoordinationUnavailable:
        return
