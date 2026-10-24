"""Wall-clock deadline for a DuckDB statement.

DuckDB has no per-statement timeout setting, but a connection (or cursor)
can be interrupted, which is what makes a deadline real rather than
advisory: the running statement aborts with ``duckdb.InterruptException``
and the caller gets an error instead of a server thread held for as long as
the query cares to run.

Shared by ``app.api.query.run_catalog_query`` (the analytics connection) and
``connectors.internal.access.execute_internal_query`` (the internal-tables
cursor), so a caller-supplied ``timeout_s`` binds whichever engine runs the
statement.

A :class:`QueryCancellation` made current with :func:`cancelled_by` ends the
statement early on demand: every deadline armed under it is fired when the
cancellation is, which is how ``POST /api/query`` stops a statement whose
client has disconnected.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any


class QueryDeadline:
    """One armed deadline; ``cancel()`` disarms it for good.

    ``threading.Timer.cancel()`` alone cannot stop a callback that has
    already started, and a DuckLake cursor shares one physical connection
    with every other query -- so a late ``interrupt()`` would abort an
    unrelated statement. The callback therefore checks ``active`` and calls
    ``interrupt()`` under the same lock ``cancel()`` takes: once ``cancel()``
    returns, the interrupt either already happened (to the statement it
    belonged to) or never will. The same guard covers an interrupt requested
    by the :class:`QueryCancellation` the deadline was armed under.
    """

    def __init__(self, target: Any, timeout_s: float | None, cancellation: QueryCancellation | None = None) -> None:
        self._target = target
        self._lock = threading.Lock()
        self._active = True
        self._cancellation = cancellation
        self._timer = None if timeout_s is None else threading.Timer(timeout_s, self._fire)
        if self._timer is not None:
            self._timer.daemon = True

    def start(self) -> None:
        if self._timer is not None:
            self._timer.start()
        if self._cancellation is not None and not self._cancellation._track(self):
            self._fire()

    def _before_interrupt(self) -> None:
        """Seam for tests that pause inside the guarded window."""

    def _fire(self) -> None:
        with self._lock:
            if not self._active:
                return
            self._active = False
            self._before_interrupt()
            self._target.interrupt()

    def cancel(self) -> None:
        with self._lock:
            self._active = False
        if self._timer is not None:
            self._timer.cancel()
        if self._cancellation is not None:
            self._cancellation._untrack(self)


class QueryCancellation:
    """Ends every statement armed under it, at once, when ``cancel()`` is called."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cancelled = False
        self._armed: set[QueryDeadline] = set()

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def cancel(self) -> None:
        with self._lock:
            self._cancelled = True
            armed = list(self._armed)
        for deadline in armed:
            deadline._fire()

    def _track(self, deadline: QueryDeadline) -> bool:
        with self._lock:
            if self._cancelled:
                return False
            self._armed.add(deadline)
            return True

    def _untrack(self, deadline: QueryDeadline) -> None:
        with self._lock:
            self._armed.discard(deadline)


_current_cancellation: ContextVar[QueryCancellation | None] = ContextVar("query_cancellation", default=None)


@contextmanager
def cancelled_by(cancellation: QueryCancellation) -> Iterator[None]:
    """Arm every deadline opened inside the block under ``cancellation``."""
    token = _current_cancellation.set(cancellation)
    try:
        yield
    finally:
        _current_cancellation.reset(token)


def interrupted_reason() -> str:
    """Why an interrupted statement stopped: its client left, or its deadline passed."""
    cancellation = _current_cancellation.get()
    if cancellation is not None and cancellation.cancelled:
        return "query cancelled because the client disconnected"
    return "query timed out"


def arm_query_deadline(target: Any, timeout_s: float | None) -> QueryDeadline | None:
    """Interrupt ``target`` after ``timeout_s`` seconds, or return ``None``.

    ``target`` is anything with an ``interrupt()`` method (a DuckDB
    connection or cursor). The caller cancels the returned deadline on every
    exit path; after ``cancel()`` returns, ``target`` is never interrupted.
    Inside :func:`cancelled_by` the deadline is armed even without a
    ``timeout_s``, so the cancellation can still end the statement.
    """
    cancellation = _current_cancellation.get()
    bounded = bool(timeout_s) and timeout_s > 0
    if not bounded and cancellation is None:
        return None
    deadline = QueryDeadline(target, float(timeout_s) if bounded else None, cancellation)
    deadline.start()
    return deadline
