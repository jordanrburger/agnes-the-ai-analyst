from __future__ import annotations

import json
import logging
import threading
from datetime import UTC, datetime
from typing import Any

log = logging.getLogger(__name__)

THROTTLE_S = 0.3
PHASE_FETCHING = "fetching"
PHASE_COMPUTING = "computing"
RUNNING = "running"
DONE = "done"
FAILED = "failed"
STATES = frozenset({RUNNING, DONE, FAILED})
PHASES = frozenset({PHASE_FETCHING, PHASE_COMPUTING})


def idle() -> dict[str, Any]:
    return {"state": "idle"}


def progress_key(lease: str, run_id: str) -> str:
    return f"{lease}:progress:{run_id}"


def _count(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


class Recorder:
    def __init__(
        self,
        cache: Any,
        lease: str,
        *,
        run_id: str,
        fence: int,
        fetches: list[tuple[str, str]],
        ttl_s: int,
        throttle_s: float = THROTTLE_S,
    ) -> None:
        self._cache = cache
        self._key = progress_key(lease, run_id)
        self._ttl_s = max(1, int(ttl_s))
        self._throttle_s = throttle_s
        self._lock = threading.Lock()
        self._index = {name: i for i, (name, _source) in enumerate(fetches)}
        self._state: dict[str, Any] = {
            "run_id": run_id,
            "fence": fence,
            "started_at": datetime.now(UTC).isoformat(),
            "phase": PHASE_FETCHING,
            "fetches": [
                {"name": name, "source": source, "pages_received": 0, "pages_expected": None, "state": RUNNING}
                for name, source in fetches
            ],
        }
        self._dirty = threading.Event()
        self._stop = threading.Event()
        self._dirty.set()
        self._thread = threading.Thread(target=self._loop, name="artifact-fetch-progress", daemon=True)
        self._thread.start()

    def update(self, name: str, pages: int, expected: int | None, state: str) -> None:
        with self._lock:
            index = self._index.get(name)
            if index is None:
                return
            entry = self._state["fetches"][index]
            entry["pages_received"] = _count(pages) or 0
            entry["pages_expected"] = _count(expected)
            entry["state"] = state if state in STATES else RUNNING
        self._dirty.set()

    def computing(self) -> None:
        with self._lock:
            self._state["phase"] = PHASE_COMPUTING
            for entry in self._state["fetches"]:
                if entry["state"] == RUNNING:
                    entry["state"] = FAILED
        self._dirty.set()

    def close(self) -> None:
        self._stop.set()
        self._dirty.set()

    def _loop(self) -> None:
        try:
            while self._dirty.wait(self._ttl_s) and not self._stop.is_set():
                self._dirty.clear()
                self._write()
                self._stop.wait(self._throttle_s)
        finally:
            self._delete()

    def _write(self) -> None:
        try:
            with self._lock:
                raw = json.dumps(self._state)
            self._cache.kv_set(self._key, raw, ttl_s=self._ttl_s)
        except Exception:
            log.warning("artifacts: could not record the progress of a fetch run", exc_info=True)

    def _delete(self) -> None:
        try:
            self._cache.kv_delete(self._key)
        except Exception:
            log.warning("artifacts: could not clear the progress of a fetch run", exc_info=True)


def _public_fetch(entry: Any) -> dict[str, Any] | None:
    if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
        return None
    state = entry.get("state")
    source = entry.get("source")
    return {
        "name": entry["name"],
        "source": source if isinstance(source, str) else None,
        "pages_received": _count(entry.get("pages_received")) or 0,
        "pages_expected": _count(entry.get("pages_expected")),
        "state": state if state in STATES else RUNNING,
    }


def read(cache: Any, lease: str) -> dict[str, Any]:
    try:
        owner = cache.lease_owner(lease)
        if not owner:
            return idle()
        raw = cache.kv_get(progress_key(lease, owner))
        payload = json.loads(raw) if raw else None
    except Exception:
        log.warning("artifacts: could not read the progress of a fetch run", exc_info=True)
        return idle()
    if not isinstance(payload, dict) or payload.get("run_id") != owner:
        return idle()
    fetches = [f for f in (_public_fetch(e) for e in payload.get("fetches") or []) if f is not None]
    phase = payload.get("phase")
    return {
        "state": "running",
        "phase": phase if phase in PHASES else PHASE_FETCHING,
        "started_at": payload.get("started_at") if isinstance(payload.get("started_at"), str) else None,
        "fetches": fetches,
    }
