from __future__ import annotations

import contextvars
import hashlib
import json
import logging
import math
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from time import monotonic
from typing import Any

from src.artifacts import row_cap
from src.artifacts.errors import ArtifactError
from src.artifacts.queries import Manifest, Query

logger = logging.getLogger(__name__)

UNAVAILABLE = "row_check_unavailable"
DEADLINE_DEFAULT_S = 20
DEADLINE = "deadline"
ENGINE_ERROR = "engine_error"
NO_ACCOUNT = "no_account"
NOT_STARTED = "not_started"
VIEWER_MODE = "not_checked_viewer_mode"
BYTE_LIMIT = "byte_limit"
REASONS: dict[str, str] = {
    DEADLINE: "the check did not finish within the publish deadline",
    ENGINE_ERROR: "the query could not be run for the check",
    NO_ACCOUNT: "the backing account is not available",
    NOT_STARTED: "the check could not start",
    VIEWER_MODE: (
        "the row cap was not checked at publish because each reader sees their own rows; "
        "a reader whose result is over the cap sees an error"
    ),
    BYTE_LIMIT: "the result reached the byte limit before the row cap could be checked",
}


def fingerprint(query: Query) -> str:
    entry = {key: value for key, value in query.as_dict().items() if key != "description"}
    canonical = json.dumps(entry, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def changed(candidate: Manifest | None, head: Manifest | None) -> list[Query]:
    if candidate is None:
        return []
    before = {query.name: fingerprint(query) for query in (head.queries if head is not None else ())}
    return [query for query in candidate.queries if before.get(query.name) != fingerprint(query)]


def warning(query: str | None, reason_code: str) -> dict[str, Any]:
    return {"code": UNAVAILABLE, "query": query, "reason_code": reason_code, "reason": REASONS[reason_code]}


def deadline_s(limits: dict) -> int:
    try:
        value = int(limits.get("publish_row_check_s") or DEADLINE_DEFAULT_S)
    except (TypeError, ValueError):
        value = DEADLINE_DEFAULT_S
    return min(DEADLINE_DEFAULT_S, max(1, value))


def check(
    live: Callable[[], Any],
    limits: dict,
    *,
    data_mode: str | None,
    identity_user_id: str | None,
    candidate: Manifest | None,
    head: Manifest | None,
    before_run: Callable[[], object] | None = None,
    artifact: dict | None = None,
    reader: Any = None,
) -> list[dict[str, Any]]:
    if data_mode not in ("shared", "viewer"):
        return []
    queries = changed(candidate, head)
    if not queries:
        return []
    if data_mode == "viewer":
        return [warning(None, VIEWER_MODE)]
    if before_run is not None:
        before_run()
    budget = deadline_s(limits)
    ends = monotonic() + budget
    progress = _Progress()
    future: Future | None = None
    try:
        future = _EXECUTOR.submit(
            contextvars.copy_context().run, _run_all, live, identity_user_id, artifact, reader, queries, ends, progress
        )
        future.result(timeout=budget)
        return _unsettled(progress, queries, DEADLINE)
    except FutureTimeout:
        if future is not None:
            future.cancel()
        return _unsettled(progress, queries, DEADLINE)
    except row_cap.PartialResult as exc:
        if exc.code == row_cap.CODE:
            raise
        return _unsettled(progress, queries, BYTE_LIMIT)
    except Exception:
        logger.warning("artifacts: the row check at publish could not run", exc_info=True)
        return _unsettled(progress, queries, NOT_STARTED)


def _unsettled(progress: _Progress, queries: list[Query], reason: str) -> list[dict[str, Any]]:
    settled = progress.settled()
    return progress.snapshot() + [warning(query.name, reason) for query in queries if query.name not in settled]


class _Progress:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._warnings: list[dict[str, Any]] = []
        self._settled: set[str] = set()

    def settle(self, name: str, found: dict[str, Any] | None = None) -> None:
        with self._lock:
            if found is not None:
                self._warnings.append(found)
            self._settled.add(name)

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._warnings)

    def settled(self) -> set[str]:
        with self._lock:
            return set(self._settled)


def _run_all(
    live_of: Callable[[], Any],
    identity_user_id: str | None,
    artifact: dict | None,
    reader: Any,
    queries: list[Query],
    ends: float,
    progress: _Progress,
) -> list[dict[str, Any]]:
    if monotonic() >= ends:
        return progress.snapshot()
    live = live_of()
    try:
        identity = live.row_check_identity(identity_user_id, artifact, reader)
    except ArtifactError as exc:
        reason = NO_ACCOUNT if exc.code == "data_identity_unavailable" else NOT_STARTED
        for query in queries:
            progress.settle(query.name, warning(query.name, reason))
        return progress.snapshot()
    for query in queries:
        remaining = ends - monotonic()
        if remaining <= 0:
            progress.settle(query.name, warning(query.name, DEADLINE))
            continue
        found: dict[str, Any] | None = None
        over: row_cap.PartialResult | None = None
        try:
            live.check_row_cap(query, identity, timeout_s=max(1, math.ceil(remaining)))
        except row_cap.PartialResult as exc:
            if exc.code == row_cap.CODE:
                over = exc
            else:
                found = warning(query.name, BYTE_LIMIT)
        except Exception:
            logger.warning("artifacts: the row check of query %s could not run", query.name, exc_info=True)
            found = warning(query.name, ENGINE_ERROR)
        if monotonic() > ends:
            progress.settle(query.name, warning(query.name, DEADLINE))
            continue
        if over is not None:
            raise over
        progress.settle(query.name, found)
    return progress.snapshot()


_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="artifact-row-check")


__all__ = ["DEADLINE_DEFAULT_S", "REASONS", "UNAVAILABLE", "changed", "check", "deadline_s", "fingerprint", "warning"]
