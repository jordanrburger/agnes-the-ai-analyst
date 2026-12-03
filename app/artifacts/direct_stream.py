from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import threading
import time
from collections.abc import AsyncIterator, Callable
from typing import Any
from uuid import uuid4

from starlette.responses import StreamingResponse

from src.artifacts import refresh_timing
from src.artifacts.errors import ArtifactError

log = logging.getLogger(__name__)

MEDIA_TYPE = "application/x-ndjson"
DISCONNECT_CHECK_S = 1.0
BUFFERED_LINES_PER_SLOT = 2
STALL_CHECK_S = 0.5

_END = object()
_ADMISSIONS: dict[str, str] = {}
_ADMISSIONS_LOCK = threading.Lock()
_clock: Callable[[], float] = time.monotonic


def admit(reader_id: str) -> str:
    from app.artifacts.viewer_refresh_runs import MAX_ACTIVE, MAX_ACTIVE_PER_READER

    with _ADMISSIONS_LOCK:
        mine = sum(1 for reader in _ADMISSIONS.values() if reader == reader_id)
        if len(_ADMISSIONS) >= MAX_ACTIVE or mine >= MAX_ACTIVE_PER_READER:
            raise ArtifactError(
                "direct_open_busy",
                429,
                "too many live-data opens are running right now, so this one did not start",
                hint="reload the report in a moment",
            )
        admission = uuid4().hex
        _ADMISSIONS[admission] = reader_id
        return admission


def release(admission: str) -> None:
    with _ADMISSIONS_LOCK:
        _ADMISSIONS.pop(admission, None)


def admitted() -> int:
    with _ADMISSIONS_LOCK:
        return len(_ADMISSIONS)


def buffered_lines(workers: int) -> int:
    return max(1, workers) * BUFFERED_LINES_PER_SLOT


def done_line(generation: int) -> bytes:
    return json.dumps({"done": True, "generation": generation}, separators=(",", ":")).encode("utf-8") + b"\n"


class DirectRun:
    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        generation: int,
        timing: Any,
        buffered: int,
        admission: str,
        stall_s: float,
    ) -> None:
        self.loop = loop
        self.generation = generation
        self.timing = timing
        self.admission = admission
        self.stall_s = stall_s
        self.queue: asyncio.Queue[Any] = asyncio.Queue()
        self.cancelled = threading.Event()
        self.consumed = threading.Event()
        self.room = threading.Semaphore(buffered)
        self.status = "not_delivered"
        self.producer: threading.Thread | None = None
        self._handoff = threading.Lock()
        self._pending = 0
        self._waiting_since: float | None = None

    def put(self, item: Any) -> None:
        with self._handoff:
            self._pending += 1
            if self._pending == 1:
                self._waiting_since = _clock()
        try:
            self.loop.call_soon_threadsafe(self.queue.put_nowait, item)
        except RuntimeError:
            self.cancelled.set()

    def took(self) -> None:
        with self._handoff:
            self._pending = max(0, self._pending - 1)
            self._waiting_since = _clock() if self._pending else None

    def stalled(self) -> bool:
        with self._handoff:
            since = self._waiting_since
        return since is not None and _clock() - since >= self.stall_s

    def _await_consumer(self) -> None:
        while not self.consumed.wait(min(STALL_CHECK_S, self.stall_s)):
            if self.stalled():
                self.cancelled.set()
                return

    def produce(self, live: Any, ctx: Any, request: Any, queries: list[Any]) -> None:
        from src.request_memo import without_request_memo

        outcomes: dict[int, str] = {}
        try:
            with refresh_timing.active(self.timing), without_request_memo():
                live.run_direct(
                    ctx.artifact,
                    ctx.user,
                    queries,
                    generation=self.generation,
                    emit=self.put,
                    cancelled=self.cancelled,
                    room=self.room,
                    http_request=request,
                    stalled=self.stalled,
                    outcomes=outcomes,
                )
        except Exception:
            log.exception("artifacts: a direct live-data open failed")
            self.cancelled.set()
        finally:
            self.put(_END)
            try:
                self._await_consumer()
            finally:
                release(self.admission)
                refresh_timing.finish(self.timing, status=self.status, error_type=None)
                audit_variants(ctx, queries, outcomes)


def audit_variants(ctx: Any, queries: list[Any], outcomes: dict[int, str]) -> None:
    from src.audit_context import without_write_tracking
    from src.audit_helpers import log_safe

    share_id = str(ctx.artifact.get("share_id") or "")
    for position, query in enumerate(queries):
        plan = getattr(query, "plan", None)
        if plan is None:
            continue
        with without_write_tracking():
            log_safe(
                user_id=ctx.user_id,
                action="artifact.data.filtered_run",
                resource=f"artifact:{share_id}",
                params={
                    "query": plan.query.name,
                    "filter_keys": list(plan.filter_keys),
                    "time_range": plan.used_range,
                    "param_names": list(plan.param_names),
                    "status": outcomes.get(position, "not_run"),
                    "surface": "reader_host",
                    "mode": "direct",
                },
            )


def start(
    live: Any,
    ctx: Any,
    request: Any,
    queries: list[Any],
    *,
    generation: int,
    timing: Any,
    buffered: int,
    admission: str,
    stall_s: float,
) -> DirectRun:
    try:
        run = DirectRun(asyncio.get_running_loop(), generation, timing, buffered, admission, stall_s)
        run.producer = threading.Thread(
            target=contextvars.copy_context().run,
            args=(run.produce, live, ctx, request, queries),
            name="artifact-direct-open",
            daemon=True,
        )
        run.producer.start()
    except BaseException:
        release(admission)
        raise
    return run


def response(run: DirectRun, request: Any) -> StreamingResponse:
    from app.artifacts.headers import apply_chrome_headers

    streamed = StreamingResponse(_lines(run, request), media_type=MEDIA_TYPE)
    apply_chrome_headers(streamed)
    streamed.headers["cache-control"] = "private, no-store"
    streamed.headers["x-accel-buffering"] = "no"
    return streamed


async def _lines(run: DirectRun, request: Any) -> AsyncIterator[bytes]:
    status = "failed"
    try:
        while True:
            try:
                item = await asyncio.wait_for(run.queue.get(), timeout=DISCONNECT_CHECK_S)
            except TimeoutError:
                if await request.is_disconnected():
                    status = "disconnected"
                    return
                continue
            if item is _END:
                break
            yield item
            run.room.release()
            run.took()
        if run.cancelled.is_set():
            return
        yield done_line(run.generation)
        run.took()
        status = "done"
    except BaseException:
        status = "disconnected"
        raise
    finally:
        run.status = status
        run.cancelled.set()
        run.consumed.set()
