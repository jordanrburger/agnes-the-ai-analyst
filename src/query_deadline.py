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
"""

from __future__ import annotations

import threading
from typing import Any


class QueryDeadline:
    """One armed deadline; ``cancel()`` disarms it for good.

    ``threading.Timer.cancel()`` alone cannot stop a callback that has
    already started, and a DuckLake cursor shares one physical connection
    with every other query -- so a late ``interrupt()`` would abort an
    unrelated statement. The callback therefore checks ``active`` and calls
    ``interrupt()`` under the same lock ``cancel()`` takes: once ``cancel()``
    returns, the interrupt either already happened (to the statement it
    belonged to) or never will.
    """

    def __init__(self, target: Any, timeout_s: float) -> None:
        self._target = target
        self._lock = threading.Lock()
        self._active = True
        self._timer = threading.Timer(timeout_s, self._fire)
        self._timer.daemon = True

    def start(self) -> None:
        self._timer.start()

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
        self._timer.cancel()


def arm_query_deadline(target: Any, timeout_s: float | None) -> QueryDeadline | None:
    """Interrupt ``target`` after ``timeout_s`` seconds, or return ``None``.

    ``target`` is anything with an ``interrupt()`` method (a DuckDB
    connection or cursor). The caller cancels the returned deadline on every
    exit path; after ``cancel()`` returns, ``target`` is never interrupted.
    """
    if not timeout_s or timeout_s <= 0:
        return None
    deadline = QueryDeadline(target, float(timeout_s))
    deadline.start()
    return deadline
