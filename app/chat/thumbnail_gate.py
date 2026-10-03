from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from typing import Final, TypeVar

T = TypeVar("T")

MAX_CONCURRENT_JOBS: Final = 2
MAX_WAITERS: Final = 16
ADMISSION_TIMEOUT_SECONDS: Final = 5.0
_POLL_SECONDS: Final = 0.02


class GateSaturated(Exception):
    pass


class ThumbnailGate:
    def __init__(
        self,
        workers: int = MAX_CONCURRENT_JOBS,
        waiters: int = MAX_WAITERS,
        timeout: float = ADMISSION_TIMEOUT_SECONDS,
    ) -> None:
        self._sem = threading.BoundedSemaphore(workers)
        self._max_waiters = waiters
        self._timeout = timeout
        self._waiting = 0

    async def acquire(self) -> None:
        if self._sem.acquire(blocking=False):
            return
        if self._waiting >= self._max_waiters:
            raise GateSaturated("thumbnail queue is full")
        self._waiting += 1
        try:
            loop = asyncio.get_running_loop()
            deadline = loop.time() + self._timeout
            while not self._sem.acquire(blocking=False):
                if loop.time() >= deadline:
                    raise GateSaturated("thumbnail queue timed out")
                await asyncio.sleep(_POLL_SECONDS)
        finally:
            self._waiting -= 1

    def release(self) -> None:
        self._sem.release()

    async def run_held(self, fn: Callable[[], T]) -> T:
        def worker() -> T:
            try:
                return fn()
            finally:
                self._sem.release()

        loop = asyncio.get_running_loop()
        try:
            future = loop.run_in_executor(None, worker)
        except BaseException:
            self._sem.release()
            raise
        return await asyncio.shield(future)
