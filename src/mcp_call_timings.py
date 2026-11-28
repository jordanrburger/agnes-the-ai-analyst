from __future__ import annotations

import contextlib
import contextvars
import functools
import time
from collections.abc import Callable, Iterator
from typing import Any, TypeVar

_T = TypeVar("_T")


class CallTimings:
    __slots__ = ("_seconds", "_flags", "_call_started")

    def __init__(self) -> None:
        self._seconds: dict[str, float] = {}
        self._flags: dict[str, int] = {}
        self._call_started: float | None = None

    def add(self, key: str, seconds: float) -> None:
        self._seconds[key] = self._seconds.get(key, 0.0) + max(0.0, seconds)

    def flag(self, key: str, value: int) -> None:
        self._flags[key] = int(value)

    def call_sent(self) -> None:
        self._call_started = time.monotonic()

    def reply_received(self) -> None:
        started, self._call_started = self._call_started, None
        if started is not None:
            self.add("call_ms", time.monotonic() - started)

    def params(self) -> dict[str, int]:
        return {**{key: int(seconds * 1000) for key, seconds in self._seconds.items()}, **self._flags}


_CURRENT: contextvars.ContextVar[CallTimings | None] = contextvars.ContextVar("mcp_call_timings", default=None)
_CARRIED: contextvars.ContextVar[dict[str, float] | None] = contextvars.ContextVar("mcp_call_carried", default=None)


def carry(key: str, seconds: float) -> None:
    pending = dict(_CARRIED.get() or {})
    pending[key] = pending.get(key, 0.0) + max(0.0, seconds)
    _CARRIED.set(pending)


def current() -> CallTimings | None:
    return _CURRENT.get()


@contextlib.contextmanager
def recording() -> Iterator[CallTimings]:
    timings = CallTimings()
    for key, seconds in (_CARRIED.get() or {}).items():
        timings.add(key, seconds)
    _CARRIED.set(None)
    token = _CURRENT.set(timings)
    try:
        yield timings
    finally:
        _CURRENT.reset(token)


@contextlib.contextmanager
def step(key: str) -> Iterator[None]:
    timings = _CURRENT.get()
    started = time.monotonic()
    try:
        yield
    finally:
        if timings is not None:
            timings.add(key, time.monotonic() - started)


def since(key: str, started: float) -> None:
    timings = _CURRENT.get()
    if timings is not None:
        timings.add(key, time.monotonic() - started)


def flag(key: str, value: int) -> None:
    timings = _CURRENT.get()
    if timings is not None:
        timings.flag(key, value)


def offloaded(
    fn: Callable[..., _T], *, wait_key: str = "queue_ms", run_key: str | None = None, cpu: bool = True
) -> Callable[..., _T]:
    timings = _CURRENT.get()
    if timings is None:
        return fn
    submitted = time.monotonic()

    @functools.wraps(fn)
    def timed(*args: Any, **kwargs: Any) -> _T:
        started = time.monotonic()
        timings.add(wait_key, started - submitted)
        cpu_started = time.thread_time() if cpu else 0.0
        try:
            return fn(*args, **kwargs)
        finally:
            if cpu:
                timings.add("thread_cpu_ms", time.thread_time() - cpu_started)
            if run_key is not None:
                timings.add(run_key, time.monotonic() - started)

    return timed
