from __future__ import annotations

from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from src.accounts.references import HANDLERS, Ref

_ACTIVE_KINDS = ("user_id", "email", "principal")


@dataclass
class ColumnResult:
    before: int
    moved: int
    kept_conflict: int


def _quote(conn: Connection, name: str) -> str:
    return conn.dialect.identifier_preparer.quote(name)


def _match(conn: Connection, ref: Ref) -> str:
    clause = f"{_quote(conn, ref.column)} = :old"
    if ref.kind == "principal":
        clause += f" AND {_quote(conn, ref.principal_type_column)} = :principal_user_value"
    return clause


def _params(ref: Ref, old: str, new: str | None = None) -> dict[str, str]:
    params = {"old": old}
    if new is not None:
        params["new"] = new
    if ref.kind == "principal":
        params["principal_user_value"] = ref.principal_user_value
    return params


def _move_handler(conn: Connection, ref: Ref, old: str, new: str) -> ColumnResult:
    count = HANDLERS[ref.handler](conn, old, new)
    return ColumnResult(before=count, moved=count, kept_conflict=0)


def move_ref(conn: Connection, ref: Ref, old: str, new: str) -> ColumnResult:
    if ref.kind == "handler":
        return _move_handler(conn, ref, old, new)
    table = _quote(conn, ref.table)
    column = _quote(conn, ref.column)
    match = _match(conn, ref)
    before = conn.execute(sa.text(f"SELECT count(*) FROM {table} WHERE {match}"), _params(ref, old)).scalar() or 0
    if before == 0:
        return ColumnResult(0, 0, 0)
    update = sa.text(f"UPDATE {table} SET {column} = :new WHERE {match}")
    try:
        with conn.begin_nested():
            moved = conn.execute(update, _params(ref, old, new)).rowcount
        return ColumnResult(before, moved, 0)
    except IntegrityError:
        pass
    ctids = [
        row[0] for row in conn.execute(sa.text(f"SELECT ctid::text FROM {table} WHERE {match}"), _params(ref, old))
    ]
    row_update = sa.text(f"UPDATE {table} SET {column} = :new WHERE ctid = CAST(:ctid AS tid) AND {match}")
    moved = 0
    kept = 0
    for ctid in ctids:
        try:
            with conn.begin_nested():
                moved += conn.execute(row_update, {**_params(ref, old, new), "ctid": ctid}).rowcount
        except IntegrityError:
            kept += 1
    return ColumnResult(before, moved, kept)


def move_all(conn: Connection, refs: list[Ref], old: str, new: str) -> dict[str, ColumnResult]:
    results: dict[str, ColumnResult] = {}
    handlers_done: set[str] = set()
    for ref in refs:
        if ref.policy == "keep":
            continue
        if ref.kind == "handler":
            if ref.handler in handlers_done:
                continue
            handlers_done.add(ref.handler)
        results[f"{ref.table}.{ref.column}"] = move_ref(conn, ref, old, new)
    return results


def remaining(conn: Connection, refs: list[Ref], value: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for ref in refs:
        if ref.policy != "move" or ref.kind not in _ACTIVE_KINDS:
            continue
        count = (
            conn.execute(
                sa.text(f"SELECT count(*) FROM {_quote(conn, ref.table)} WHERE {_match(conn, ref)}"),
                _params(ref, value),
            ).scalar()
            or 0
        )
        counts[f"{ref.table}.{ref.column}"] = count
    return counts


def _like_escape(needle: str) -> str:
    return needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def scan_unhandled_json(
    conn: Connection,
    needles: list[str],
    json_cols: list[tuple[str, str]],
    exclude: set[str],
) -> dict[str, int]:
    if not needles:
        return {}
    params = {f"n{i}": _like_escape(needle) for i, needle in enumerate(needles)}
    found: dict[str, int] = {}
    for table, column in json_cols:
        if table == "audit_log" or table in exclude or f"{table}.{column}" in exclude:
            continue
        cast = f"CAST({_quote(conn, column)} AS text)"
        predicate = " OR ".join(f"{cast} LIKE '%' || :{name} || '%'" for name in params)
        count = conn.execute(sa.text(f"SELECT count(*) FROM {_quote(conn, table)} WHERE {predicate}"), params).scalar()
        if count:
            found[f"{table}.{column}"] = count
    return found
