"""Query reach shared by the chat landing and the memory follow-up chip:
which tables this caller can QUERY right now — stack membership plus
connection readiness — not merely which they are granted."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def accessible_tables(user: dict, conn):
    from src.rbac import get_accessible_tables
    from src.request_memo import memoized

    if not isinstance(user, dict):
        return get_accessible_tables(user, conn)
    key = ("chat_accessible_tables", user.get("id"), user.get("credential_surface"))
    if conn is None:
        return memoized(key, lambda: get_accessible_tables(user, conn))
    return memoized(key, lambda: get_accessible_tables(user, conn), on=conn)


def queryable_tables(*, user: dict, conn) -> set[str] | None:
    """Table ids the caller can query now. ``None`` means "could not tell" and
    gates nothing (the landing's rule: an empty row is the answer to a broken
    read only when the read said so).

    ``conn`` may be ``None``: ``get_accessible_tables`` opens the system
    DuckDB itself on that backend and treats the connection as vestigial on
    Postgres, where every read routes through the repository factory.
    """
    try:
        from app.services.admin_dashboard import readable_connection_ids
        from src.repositories import table_registry_repo
        from src.request_memo import memoized

        accessible = accessible_tables(user, conn)
        rows = memoized(("table_registry_list_all",), lambda: table_registry_repo().list_all()) or []
        readable = readable_connection_ids()
        ids = {r["id"] for r in rows} if accessible is None else set(accessible)
        unreadable = {r["id"] for r in rows if (r.get("connection_id") or "") and r["connection_id"] not in readable}
        return ids - unreadable
    except Exception:
        logger.exception("queryable-table lookup failed")
        return None
