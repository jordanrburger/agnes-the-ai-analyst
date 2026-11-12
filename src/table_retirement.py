from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import duckdb

from app.api.v2_cache import TTLCache

_CACHE_KEY = "retired_tables"
_cache = TTLCache(maxsize=1, ttl_seconds=300)


@dataclass(frozen=True)
class _Index:
    by_id: dict[str, dict[str, Any]] = field(default_factory=dict)
    by_name: dict[str, dict[str, Any]] = field(default_factory=dict)
    successors: dict[str, str] = field(default_factory=dict)
    ids: frozenset[str] = frozenset()


_EMPTY = _Index()


def retirement_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("table_retirement"))


def retirement_available() -> bool:
    from src.repositories import use_pg

    return bool(use_pg()) and retirement_enabled()


def invalidate() -> None:
    _cache.invalidate(_CACHE_KEY)


def _live_successor(row: dict[str, Any], by_id: dict[str, dict[str, Any]]) -> str | None:
    seen = {str(row["id"])}
    current = row
    while True:
        successor = current.get("replaced_by")
        if not successor or successor in seen or not current.get("successor_registered"):
            return None
        seen.add(successor)
        following = by_id.get(successor)
        if following is None:
            return successor
        current = following


def _load_index() -> _Index:
    from src.repositories import table_registry_repo

    retired = table_registry_repo().list_retired()
    if not retired:
        return _EMPTY
    by_id = {str(row["id"]): row for row in retired}
    by_name: dict[str, dict[str, Any]] = {}
    for row in retired:
        name = str(row.get("name") or "").lower()
        if name and not row.get("name_shadowed"):
            by_name.setdefault(name, row)
    successors = {table_id: s for table_id, row in by_id.items() if (s := _live_successor(row, by_id))}
    return _Index(by_id=by_id, by_name=by_name, successors=successors, ids=frozenset(by_id))


def _retired_index() -> _Index:
    index = _cache.get(_CACHE_KEY)
    if index is None:
        index = _load_index() if retirement_enabled() else _EMPTY
        _cache.set(_CACHE_KEY, index)
    return index


def retirement_of(table_ref: str | None) -> dict[str, Any] | None:
    if not table_ref:
        return None
    index = _retired_index()
    return index.by_id.get(table_ref) or index.by_name.get(table_ref.lower())


def retired_table_ids() -> frozenset[str]:
    return _retired_index().ids


def retired_denial(
    table_ref: str, user=None, conn: duckdb.DuckDBPyConnection | None = None, lookup: str | None = None
) -> tuple[str, bool, bool] | None:
    retirement = retirement_of(lookup or table_ref)
    if retirement is None:
        return None
    from src.rbac import can_access_table

    successor = _retired_index().successors.get(str(retirement["id"]))
    named = successor if successor and user is not None and can_access_table(user, successor, conn) else None
    if named:
        parts = [f"Table '{table_ref}' was retired; use '{named}' instead."]
    else:
        parts = [f"Table '{table_ref}' was retired and can no longer be read."]
    note = (retirement.get("retired_note") or "").strip()
    if note:
        parts.append(f"Admin note: {note}")
    if not named:
        parts.append("Run `agnes catalog` for the tables you can read.")
    return " ".join(parts), bool(successor), bool(named)


def retired_refusal(
    table_ref: str, user=None, conn: duckdb.DuckDBPyConnection | None = None, lookup: str | None = None
) -> str | None:
    denial = retired_denial(table_ref, user, conn, lookup)
    return denial[0] if denial else None


def catalog_retirement_fields() -> Callable[[str], dict[str, Any]]:
    index = _retired_index()
    replaces: dict[str, list[str]] = {}
    for table_id, successor in sorted(index.successors.items()):
        replaces.setdefault(successor, []).append(table_id)

    def fields(table_id: str) -> dict[str, Any]:
        row = index.by_id.get(table_id)
        retired = {"replaced_by": index.successors.get(table_id), "note": row.get("retired_note")} if row else None
        return {"retired": retired, "replaces": replaces.get(table_id, [])}

    return fields
