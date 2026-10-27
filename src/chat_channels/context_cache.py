from __future__ import annotations

import functools
import threading
import time
from collections.abc import Callable
from typing import Any, TypeVar

F = TypeVar("F", bound=Callable[..., Any])

TTL_SECONDS = 3.0
MAX_ENTRIES = 256

_lock = threading.Lock()
_entries: dict[tuple[str, bool, int], tuple[float, Any]] = {}


def get_or_build(channel: dict, include_ended: bool, build: Callable[[], Any]) -> Any:
    key = (str(channel["id"]), bool(include_ended), int(channel.get("context_epoch") or 0))
    now = time.monotonic()
    with _lock:
        hit = _entries.get(key)
        if hit is not None and now - hit[0] < TTL_SECONDS:
            return hit[1]
    value = build()
    with _lock:
        if len(_entries) >= MAX_ENTRIES:
            for stale in [k for k, (at, _v) in _entries.items() if now - at >= TTL_SECONDS] or list(_entries)[:64]:
                _entries.pop(stale, None)
        _entries[key] = (now, value)
    return value


def invalidate() -> None:
    with _lock:
        _entries.clear()


def invalidates_context(fn: F) -> F:
    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        invalidate()
        try:
            return fn(*args, **kwargs)
        finally:
            invalidate()

    return wrapper  # type: ignore[return-value]
