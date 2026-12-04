from __future__ import annotations

import hashlib
import threading
import time
from collections import OrderedDict
from typing import Any

SCORE_ENTRIES = 4000
SCORE_TTL_S = 600.0
RANKING_ENTRIES = 32
RANKING_TTL_S = 120.0


class TtlCache:
    def __init__(self, entries: int, ttl_s: float) -> None:
        self._limit = entries
        self._ttl_s = ttl_s
        self._lock = threading.Lock()
        self._entries: OrderedDict[bytes, tuple[float, Any]] = OrderedDict()

    def get(self, key: bytes) -> Any:
        with self._lock:
            found = self._entries.get(key)
            if found is None:
                return None
            if found[0] <= time.monotonic():
                del self._entries[key]
                return None
            self._entries.move_to_end(key)
            return found[1]

    def put(self, key: bytes, value: Any) -> None:
        with self._lock:
            self._entries[key] = (time.monotonic() + self._ttl_s, value)
            self._entries.move_to_end(key)
            while len(self._entries) > self._limit:
                self._entries.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


scores = TtlCache(SCORE_ENTRIES, SCORE_TTL_S)
rankings = TtlCache(RANKING_ENTRIES, RANKING_TTL_S)


def key(*parts: Any) -> bytes:
    return hashlib.sha256(repr(parts).encode("utf-8", "backslashreplace")).digest()


def clear() -> None:
    scores.clear()
    rankings.clear()
