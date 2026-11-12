from __future__ import annotations

import threading
import time
from collections.abc import Callable

TTL_SECONDS = 20

_lock = threading.Lock()
_memo: dict[str, tuple[float, int]] = {}
_generation = 0


def cached_count(key: str, compute: Callable[[], int | None]) -> int | None:
    now = time.monotonic()
    with _lock:
        hit = _memo.get(key)
        if hit is not None and now - hit[0] < TTL_SECONDS:
            return hit[1]
        started_at_generation = _generation
    count = compute()
    if count is not None:
        with _lock:
            if _generation == started_at_generation:
                _memo[key] = (time.monotonic(), count)
    return count


def invalidate_counts() -> None:
    global _generation
    with _lock:
        _generation += 1
        _memo.clear()
