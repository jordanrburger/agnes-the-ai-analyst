from __future__ import annotations

import threading
import time
from collections.abc import Callable

TTL_SECONDS = 20

_lock = threading.Lock()
_memo: dict[str, tuple[float, int]] = {}


def cached_count(key: str, compute: Callable[[], int | None]) -> int | None:
    now = time.monotonic()
    with _lock:
        hit = _memo.get(key)
        if hit is not None and now - hit[0] < TTL_SECONDS:
            return hit[1]
    count = compute()
    if count is not None:
        with _lock:
            _memo[key] = (time.monotonic(), count)
    return count


def invalidate_counts() -> None:
    with _lock:
        _memo.clear()
