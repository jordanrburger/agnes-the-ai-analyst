from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable
from typing import Any

from app.chat.critical_threads import critical_thread, settle_owned


class WorkspacePreparation:
    def __init__(self) -> None:
        self._locks: dict[str, asyncio.Lock] = {}
        self._tasks: set[asyncio.Task] = set()
        self._closed = False

    async def run(self, user: str, operation: Callable[[], Any], *, offload: bool) -> Any:
        if self._closed:
            raise RuntimeError("Workspace preparation is closed")
        lock = self._locks.setdefault(user.casefold(), asyncio.Lock())

        async def prepare() -> Any:
            from app.chat.early_admission import mark_startup

            mark_startup("workspace_lock_wait")
            async with lock:
                mark_startup("workspace_lock_acquired")
                if self._closed:
                    raise RuntimeError("Workspace preparation is closed")
                return await critical_thread(operation) if offload else operation()

        task = asyncio.create_task(prepare())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            task.cancel()
            with contextlib.suppress(BaseException):
                await settle_owned(task)
            raise

    def forget(self, user: str) -> None:
        lock = self._locks.get(user.casefold())
        if lock is not None and not lock.locked():
            del self._locks[user.casefold()]

    async def close(self, timeout: float | None = None) -> bool:
        self._closed = True
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            done, pending = await asyncio.wait(tasks, timeout=None if timeout is None else max(0, timeout))
            for task in done:
                with contextlib.suppress(BaseException):
                    task.result()
            return not pending
        return True
