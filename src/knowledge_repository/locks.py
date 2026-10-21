from __future__ import annotations

import threading

_guard = threading.Lock()
_locks: dict[str, threading.Lock] = {}


def writer_lock(user_id: str) -> threading.Lock:
    with _guard:
        return _locks.setdefault(user_id, threading.Lock())
