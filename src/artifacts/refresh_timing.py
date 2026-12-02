from __future__ import annotations

import contextlib
import contextvars
import logging
import re
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

log = logging.getLogger(__name__)

TOKEN_CHECKED_AT = "artifact_data_token_checked_at"

_CODE = re.compile(r"^[A-Za-z][A-Za-z0-9_.]{0,63}$")
_SPANS = (
    "queue_wait",
    "slot_wait",
    "ready",
    "entry_prepare",
    "query",
    "entry_finish",
    "publish",
    "pg_wait",
)
_SINGLE_PHASES = (
    "admit",
    "deps",
    "handler_wait",
    "handler",
    "thread_start",
    "setup",
    "lease_wait",
    "prepare",
    "certified",
    "certified_join",
    "fetches",
    "commit",
    "keep",
    "finish",
    "total",
)

_CURRENT: contextvars.ContextVar[RefreshTiming | None] = contextvars.ContextVar("artifact_refresh_timing", default=None)
_ENTRY: contextvars.ContextVar[list[float] | None] = contextvars.ContextVar(
    "artifact_refresh_timing_entry", default=None
)


def clock() -> float:
    return time.monotonic()


def _ms(seconds: float) -> int:
    return max(0, int(round(seconds * 1000)))


class RefreshTiming:
    def __init__(self, *, mode: str, user_id: str | None, share_id: str, origin: float) -> None:
        self.user_id = user_id
        self.share_id = share_id
        self.origin = origin
        self._lock = threading.Lock()
        self._values: dict[str, Any] = {"mode": mode}
        self._spans: dict[str, list[float]] = {}
        self._emitted = False

    def put(self, key: str, value: Any) -> None:
        with self._lock:
            self._values[key] = value

    def took(self, key: str, since: float, until: float | None = None) -> None:
        self.put(key, _ms((clock() if until is None else until) - since))

    def mark(self, key: str, at: float | None = None) -> None:
        self.put(key, _ms((clock() if at is None else at) - self.origin))

    def count(self, key: str, n: int = 1) -> None:
        with self._lock:
            self._values[key] = int(self._values.get(key) or 0) + n

    def span(self, name: str, seconds: float) -> None:
        seconds = max(0.0, seconds)
        with self._lock:
            held = self._spans.setdefault(name, [0.0, 0.0, 0])
            held[0] += seconds
            held[1] = max(held[1], seconds)
            held[2] += 1

    def pg_waited(self, seconds: float) -> None:
        self.span("pg_wait", seconds)

    def query_ran(self, started: float, ended: float) -> None:
        first = _ms(started - self.origin)
        last = _ms(ended - self.origin)
        with self._lock:
            known = self._values.get("first_query_start_ms")
            self._values["first_query_start_ms"] = first if known is None else min(known, first)
            self._values["last_query_end_ms"] = max(int(self._values.get("last_query_end_ms") or 0), last)
        self.span("query", ended - started)

    def snapshot(self, ended: float) -> dict[str, Any] | None:
        with self._lock:
            if self._emitted:
                return None
            self._emitted = True
            params = dict(self._values)
            spans = {name: list(held) for name, held in self._spans.items()}
        params["total_ms"] = _ms(ended - self.origin)
        for name in _SPANS:
            held = spans.get(name)
            if held is None:
                continue
            params[f"{name}_ms_sum"] = _ms(held[0])
            params[f"{name}_ms_max"] = _ms(held[1])
            params[f"{name}_count"] = int(held[2])
        admitted = [params.get(key) for key in ("deps_ms", "handler_wait_ms", "handler_ms")]
        if all(isinstance(value, int) for value in admitted):
            params["admit_ms"] = sum(admitted)
        done = params.get("queries_done_ms")
        if isinstance(done, int):
            params["finish_ms"] = max(0, params["total_ms"] - done)
        return params


def begin(
    mode: str,
    *,
    user_id: str | None,
    share_id: str,
    entered: float,
    request: Any = None,
    run_id: str | None = None,
) -> RefreshTiming | None:
    try:
        from src.audit_context import auto_duration_ms

        age_ms = auto_duration_ms()
        origin = min(entered, clock() - age_ms / 1000) if age_ms is not None else entered
        timing = RefreshTiming(mode=mode, user_id=user_id, share_id=share_id, origin=origin)
        if run_id is not None:
            timing.put("run_id", run_id)
        checked = _token_checked_at(request)
        if age_ms is not None and checked is not None and origin <= checked <= entered:
            timing.took("deps_ms", origin, checked)
            timing.took("handler_wait_ms", checked, entered)
        elif age_ms is not None:
            timing.took("deps_ms", origin, entered)
            timing.put("handler_wait_ms", 0)
        return timing
    except Exception:
        log.warning("artifacts: could not start timing a viewer refresh", exc_info=True)
        return None


def _token_checked_at(request: Any) -> float | None:
    try:
        value = getattr(request.state, TOKEN_CHECKED_AT, None) if request is not None else None
    except Exception:
        return None
    return float(value) if isinstance(value, (int, float)) else None


def token_checked(request: Any) -> None:
    try:
        setattr(request.state, TOKEN_CHECKED_AT, clock())
    except Exception:
        log.debug("artifacts: could not stamp the data token check", exc_info=True)


def admitted(timing: RefreshTiming | None, entered: float) -> None:
    if timing is not None:
        _safely(timing.took, "handler_ms", entered)


def current() -> RefreshTiming | None:
    return _CURRENT.get()


@contextlib.contextmanager
def active(timing: RefreshTiming | None) -> Iterator[None]:
    if timing is None:
        yield
        return
    from src.db_pg import reset_connection_wait_sink, set_connection_wait_sink

    token = _CURRENT.set(timing)
    sink = set_connection_wait_sink(timing)
    try:
        yield
    finally:
        reset_connection_wait_sink(sink)
        _CURRENT.reset(token)


def _safely(fn: Callable[..., Any], *args: Any) -> None:
    try:
        fn(*args)
    except Exception:
        log.debug("artifacts: a viewer refresh timing step failed", exc_info=True)


def put(key: str, value: Any) -> None:
    timing = _CURRENT.get()
    if timing is not None:
        _safely(timing.put, key, value)


def took(key: str, since: float) -> None:
    timing = _CURRENT.get()
    if timing is not None:
        _safely(timing.took, key, since)


def mark(key: str) -> None:
    timing = _CURRENT.get()
    if timing is not None:
        _safely(timing.mark, key)


def count(key: str) -> None:
    timing = _CURRENT.get()
    if timing is not None:
        _safely(timing.count, key)


def span(name: str, since: float) -> None:
    timing = _CURRENT.get()
    if timing is not None:
        _safely(timing.span, name, clock() - since)


@contextlib.contextmanager
def phase(key: str) -> Iterator[None]:
    timing = _CURRENT.get()
    if timing is None:
        yield
        return
    started = clock()
    try:
        yield
    finally:
        _safely(timing.took, key, started)


@contextlib.contextmanager
def spanned(name: str) -> Iterator[None]:
    timing = _CURRENT.get()
    if timing is None:
        yield
        return
    started = clock()
    try:
        yield
    finally:
        _safely(timing.span, name, clock() - started)


def timed(key: str, fn: Callable[..., Any]) -> Callable[..., Any]:
    timing = _CURRENT.get()
    if timing is None:
        return fn

    def run(*args: Any, **kwargs: Any) -> Any:
        started = clock()
        try:
            return fn(*args, **kwargs)
        finally:
            _safely(timing.took, key, started)

    return run


@contextlib.contextmanager
def entry() -> Iterator[None]:
    timing = _CURRENT.get()
    if timing is None:
        yield
        return
    marks = [clock(), 0.0, 0.0]
    token = _ENTRY.set(marks)
    try:
        yield
    finally:
        _ENTRY.reset(token)
        ended = clock()
        if marks[1]:
            _safely(timing.span, "entry_prepare", marks[1] - marks[0])
            _safely(timing.span, "entry_finish", ended - marks[2])
        else:
            _safely(timing.span, "entry_prepare", ended - marks[0])


@contextlib.contextmanager
def runner() -> Iterator[None]:
    timing = _CURRENT.get()
    marks = _ENTRY.get()
    if timing is None or marks is None or marks[1]:
        yield
        return
    marks[1] = clock()
    try:
        yield
    finally:
        marks[2] = clock()
        _safely(timing.query_ran, marks[1], marks[2])


def error_code(exc: BaseException | None) -> str | None:
    if exc is None:
        return None
    code = getattr(exc, "code", None)
    if isinstance(code, str) and _CODE.match(code):
        return code
    return type(exc).__name__[:64]


def answer_code(error: dict | None) -> str | None:
    if not isinstance(error, dict):
        return None
    body = error.get("body")
    code = body.get("error") if isinstance(body, dict) else None
    if isinstance(code, str) and _CODE.match(code):
        return code
    status = error.get("status")
    return f"http_{status}" if isinstance(status, int) else "refused"


def finish(timing: RefreshTiming | None, *, status: str, error_type: str | None = None) -> None:
    if timing is None:
        return
    try:
        params = timing.snapshot(clock())
        if params is None:
            return
        params["status"] = status
        if error_type:
            params["error_type"] = error_type
        _observe(params)
        contextvars.copy_context().run(_write, timing.user_id, timing.share_id, params)
    except Exception:
        log.warning("artifacts: could not record the timing of a viewer refresh", exc_info=True)


def _observe(params: dict[str, Any]) -> None:
    from app.observability.metrics import record_artifact_live_phase

    for name in _SINGLE_PHASES:
        value = params.get(f"{name}_ms")
        if isinstance(value, int):
            record_artifact_live_phase(f"refresh_{name}", value / 1000)
    for name in _SPANS:
        value = params.get(f"{name}_ms_sum")
        if isinstance(value, int):
            record_artifact_live_phase(f"refresh_{name}", value / 1000)


def _write(user_id: str | None, share_id: str, params: dict[str, Any]) -> None:
    from src.audit_context import without_write_tracking
    from src.audit_helpers import log_safe
    from src.db_pg import set_connection_wait_sink

    _CURRENT.set(None)
    set_connection_wait_sink(None)
    with without_write_tracking():
        log_safe(
            user_id=user_id,
            action="artifact.data.viewer_refresh_timed",
            resource=f"artifact:{share_id}",
            params=params,
            duration_ms=params.get("total_ms"),
        )
