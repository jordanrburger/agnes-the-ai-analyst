from __future__ import annotations

import threading
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AbstractContextManager, ExitStack, contextmanager
from typing import Any, TypeVar

from fastapi import HTTPException
from starlette.concurrency import iterate_in_threadpool

from app.instance_config import get_value

_DEFAULT_MAX_CONCURRENT = 4
_DEFAULT_TIMEOUT_SECONDS = 120
_RETRY_AFTER_SECONDS = 30

_slots_lock = threading.Lock()
_running = 0


def _positive_setting(key: str, default: int) -> int:
    raw = get_value("wallet", key, default=default)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def export_timeout_ms() -> int:
    return _positive_setting("export_timeout_seconds", _DEFAULT_TIMEOUT_SECONDS) * 1000


def running_exports() -> int:
    with _slots_lock:
        return _running


@contextmanager
def export_slot() -> Iterator[None]:
    global _running
    cap = _positive_setting("export_max_concurrent", _DEFAULT_MAX_CONCURRENT)
    with _slots_lock:
        if _running >= cap:
            raise HTTPException(
                status_code=429,
                detail={
                    "code": "export_busy",
                    "message": f"{cap} CSV exports are already running on this server; try again shortly.",
                },
                headers={"Retry-After": str(_RETRY_AFTER_SECONDS)},
            )
        _running += 1
    try:
        yield
    finally:
        with _slots_lock:
            _running -= 1


_T = TypeVar("_T")


def open_export(source: Callable[[int], AbstractContextManager[_T]]) -> tuple[ExitStack, _T]:
    stack = ExitStack()
    try:
        stack.enter_context(export_slot())
        opened = stack.enter_context(source(export_timeout_ms()))
    except BaseException:
        stack.close()
        raise
    return stack, opened


class CsvExport:
    def __init__(self, stack: ExitStack, lines: Iterator[str]):
        self._stack = stack
        self._lines = lines
        self._lock = threading.Lock()
        self._closed = False

    def __iter__(self) -> CsvExport:
        return self

    def __next__(self) -> str:
        if self._closed:
            raise StopIteration
        try:
            return next(self._lines)
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        try:
            close_lines: Any = getattr(self._lines, "close", None)
            if close_lines is not None:
                close_lines()
        finally:
            self._stack.close()

    def __del__(self) -> None:
        self.close()


async def stream_export(export: CsvExport) -> AsyncIterator[str]:
    try:
        async for chunk in iterate_in_threadpool(export):
            yield chunk
    finally:
        export.close()
