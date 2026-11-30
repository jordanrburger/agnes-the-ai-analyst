from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import OrderedDict
from typing import Any

MAX_KEYS = 4096
TTL_S = 7 * 24 * 3600
WEIGHT = 0.5
STEP_S = 0.25
PAGE_S = 0.2

_lock = threading.Lock()
_estimates: OrderedDict[str, tuple[float, float]] = OrderedDict()


def key(artifact_id: Any, name: str, definition: dict[str, Any], certification: Any, fetches: Any) -> str:
    material = {
        "artifact": str(artifact_id),
        "entry": name,
        "query": definition.get("id"),
        "certification": (certification or {}).get("id"),
        "definition_hash": (certification or {}).get("definition_hash"),
        "fetches": fetches,
    }
    return hashlib.sha256(json.dumps(material, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _coarse(seconds: float) -> float:
    return max(STEP_S, round(seconds / STEP_S) * STEP_S)


def estimate(timing: str | None) -> float | None:
    if timing is None:
        return None
    with _lock:
        found = _estimates.get(timing)
        if found is None:
            return None
        if time.monotonic() - found[1] > TTL_S:
            del _estimates[timing]
            return None
        _estimates.move_to_end(timing)
        return found[0]


def record(timing: str, seconds: float) -> None:
    now = time.monotonic()
    with _lock:
        prior = _estimates.pop(timing, None)
        if prior is not None and now - prior[1] <= TTL_S:
            seconds = WEIGHT * seconds + (1 - WEIGHT) * prior[0]
        _estimates[timing] = (_coarse(seconds), now)
        while len(_estimates) > MAX_KEYS:
            _estimates.popitem(last=False)


def hint_s(pages: int) -> float:
    return max(1, pages) * PAGE_S
