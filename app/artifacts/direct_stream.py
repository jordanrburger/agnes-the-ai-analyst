from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable
from typing import Any

from starlette.responses import StreamingResponse

from src.artifacts.compute import END, ComputeRun

log = logging.getLogger(__name__)

MEDIA_TYPE = "application/x-ndjson"
DISCONNECT_CHECK_S = 1.0


def done_line(generation: int) -> bytes:
    return json.dumps({"done": True, "generation": generation}, separators=(",", ":")).encode("utf-8") + b"\n"


def sink(loop: asyncio.AbstractEventLoop, queue: asyncio.Queue[Any]) -> Callable[[Any], None]:
    def hand_over(item: Any) -> None:
        loop.call_soon_threadsafe(queue.put_nowait, item)

    return hand_over


def response(run: ComputeRun, queue: asyncio.Queue[Any], request: Any) -> StreamingResponse:
    from app.artifacts.headers import apply_chrome_headers

    streamed = StreamingResponse(_lines(run, queue, request), media_type=MEDIA_TYPE)
    apply_chrome_headers(streamed)
    streamed.headers["cache-control"] = "private, no-store"
    streamed.headers["x-accel-buffering"] = "no"
    return streamed


async def _lines(run: ComputeRun, queue: asyncio.Queue[Any], request: Any) -> AsyncIterator[bytes]:
    status = "failed"
    try:
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=DISCONNECT_CHECK_S)
            except TimeoutError:
                if await request.is_disconnected():
                    status = "disconnected"
                    return
                continue
            if item is END:
                break
            yield item.wire
            run.taken(item)
        if run.cancelled.is_set():
            return
        yield done_line(run.generation)
        run.taken(END)
        status = "done"
    except BaseException:
        status = "disconnected"
        raise
    finally:
        run.close(status)
