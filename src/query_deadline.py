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


def arm_query_deadline(target: Any, timeout_s: float | None) -> threading.Timer | None:
    """Interrupt ``target`` after ``timeout_s`` seconds, or return ``None``.

    ``target`` is anything with an ``interrupt()`` method (a DuckDB
    connection or cursor). The caller cancels the returned timer on every
    exit path.
    """
    if not timeout_s or timeout_s <= 0:
        return None
    timer = threading.Timer(float(timeout_s), target.interrupt)
    timer.daemon = True
    timer.start()
    return timer
