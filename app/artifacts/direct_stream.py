from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import threading
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

from starlette.responses import StreamingResponse

from src.artifacts import refresh_timing
from src.artifacts.errors import ArtifactError

log = logging.getLogger(__name__)

MEDIA_TYPE = "application/x-ndjson"
DISCONNECT_CHECK_S = 1.0
BUFFERED_LINES_PER_SLOT = 2

_END = object()
_ADMISSIONS: dict[str, str] = {}
_ADMISSIONS_LOCK = threading.Lock()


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

    def put(self, item: Any) -> None:
        try:
            self.loop.call_soon_threadsafe(self.queue.put_nowait, item)
        except RuntimeError:
            self.cancelled.set()

    def produce(self, live: Any, ctx: Any, request: Any, queries: list[Any]) -> None:
        from src.request_memo import without_request_memo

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
                    stall_s=self.stall_s,
                )
        except Exception:
            log.exception("artifacts: a direct live-data open failed")
            self.cancelled.set()
        finally:
            self.put(_END)
            release(self.admission)
            if not self.consumed.wait(self.stall_s):
                self.cancelled.set()
            refresh_timing.finish(self.timing, status=self.status, error_type=None)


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
        if run.cancelled.is_set():
            return
        yield done_line(run.generation)
        status = "done"
    except BaseException:
        status = "disconnected"
        raise
    finally:
        run.status = status
        run.cancelled.set()
        run.consumed.set()
