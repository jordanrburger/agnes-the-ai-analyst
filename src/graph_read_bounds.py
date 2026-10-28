from __future__ import annotations

import contextlib
from collections.abc import Iterator

import sqlalchemy as sa

from app.instance_config import get_value
from src.db_pg import bounded_statements, exceeded_statement_bound

LIBRARY_READ_TIMEOUT_S_DEFAULT = 20
LIBRARY_READ_TIMEOUT_S_MAX = 2_147_483


class LibraryReadTimeoutMisconfigured(RuntimeError):
    reason = "graph_library_timeout_misconfigured"


def check_library_read_timeout_s(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 < value <= LIBRARY_READ_TIMEOUT_S_MAX:
        raise LibraryReadTimeoutMisconfigured(
            f"`graph.library_read_timeout_s` is {value!r}; it must be a whole number of seconds from 1 to "
            f"{LIBRARY_READ_TIMEOUT_S_MAX}. An admin can set a valid value in the server configuration."
        )
    return value


def library_read_timeout_ms() -> int:
    configured = get_value("graph", "library_read_timeout_s", default=LIBRARY_READ_TIMEOUT_S_DEFAULT)
    return check_library_read_timeout_s(configured) * 1000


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


@contextlib.contextmanager
def read_timeout_hint(what: str, reason: str) -> Iterator[None]:
    from src.repositories.graph_pg import _STATEMENT_TIMEOUT_MS, GraphQueryTimeout, _read_timeout_message

    try:
        yield
    except sa.exc.DBAPIError as exc:
        if not exceeded_statement_bound(exc):
            raise
        raise GraphQueryTimeout(_read_timeout_message(what, _STATEMENT_TIMEOUT_MS), reason=reason) from exc
