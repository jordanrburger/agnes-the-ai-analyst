from __future__ import annotations

import threading
import time

APP_SCREENSHOTS = "app_screenshots"
ARTIFACT_PREVIEWS = "artifact_previews"
YIELD_S = 30.0

_lock = threading.Lock()
_yielding: dict[str, float] = {}


def may_claim(kind: str) -> bool:
    with _lock:
        until = _yielding.get(kind)
        if until is None:
            return True
        if time.monotonic() >= until:
            _yielding.pop(kind, None)
            return True
        return False


def hand_over(kind: str, to: str) -> None:
    with _lock:
        _yielding.pop(to, None)
        _yielding[kind] = time.monotonic() + YIELD_S


def take_back(kind: str) -> bool:
    with _lock:
        until = _yielding.pop(kind, None)
    return until is not None and time.monotonic() < until
