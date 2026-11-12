from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any, TypeVar

logger = logging.getLogger(__name__)
T = TypeVar("T")


async def settle_owned(task: asyncio.Task[T]) -> T:  # noqa: UP047
    while True:
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            if task.done():
                return task.result()


async def critical_thread(  # noqa: UP047
    operation: Callable[..., T], *args: Any, on_cancel: Callable[[T], Any] | None = None, **kwargs: Any
) -> T:
    task = asyncio.create_task(asyncio.to_thread(operation, *args, **kwargs))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        try:
            result = await settle_owned(task)
        except BaseException:
            logger.debug("Cancelled critical thread finished with an error", exc_info=True)
        else:
            if on_cancel is not None:
                cleanup = asyncio.create_task(asyncio.to_thread(on_cancel, result))
                await settle_owned(cleanup)
        raise
