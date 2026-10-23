from __future__ import annotations

import contextlib
from collections.abc import Iterator

import sqlalchemy as sa

from app.instance_config import get_value
from src.db_pg import bounded_statements, exceeded_statement_bound

LIBRARY_READ_TIMEOUT_S_DEFAULT = 20
LIBRARY_READ_TIMEOUT_S_MAX = 2_147_483


def library_read_timeout_ms() -> int:
    configured = get_value("graph", "library_read_timeout_s", default=LIBRARY_READ_TIMEOUT_S_DEFAULT)
    if isinstance(configured, bool) or not isinstance(configured, int) or not 0 < configured <= LIBRARY_READ_TIMEOUT_S_MAX:
        configured = LIBRARY_READ_TIMEOUT_S_DEFAULT
    return configured * 1000


@contextlib.contextmanager
def library_read_bound(what: str) -> Iterator[None]:
    from src.repositories.graph_pg import GraphQueryTimeout

    timeout_ms = library_read_timeout_ms()
    try:
        with bounded_statements(timeout_ms):
            yield
    except sa.exc.DBAPIError as exc:
        if not exceeded_statement_bound(exc):
            raise
        raise GraphQueryTimeout(
            f"The graph {what} did not finish within {timeout_ms / 1000:g} s and was cancelled. Retry later; "
            "if it keeps timing out, an admin can raise `graph.library_read_timeout_s` in the server configuration.",
            reason="graph_library_timeout",
        ) from exc
