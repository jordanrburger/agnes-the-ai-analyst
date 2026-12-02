from __future__ import annotations

import time
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError, OperationalError

from src.accounts.errors import is_conflict
from src.accounts.references import HANDLERS, Ref
from src.brain_testing.context import every_test_run


@dataclass
class ColumnResult:
    before: int
    moved: int
    kept_conflict: int
    kept_invalid: int = 0

    @property
    def kept(self) -> int:
        return self.kept_conflict + self.kept_invalid


def quote(conn: Connection, name: str) -> str:
    return conn.dialect.identifier_preparer.quote(name)


def _match(conn: Connection, ref: Ref) -> str:
    clause = f"{quote(conn, ref.column)} = :old"
    if ref.kind == "principal":
        clause += f" AND {quote(conn, ref.principal_type_column)} = :principal_user_value"
    return clause


def _params(ref: Ref, old: str, new: str | None = None) -> dict[str, str]:
    params = {"old": old}
    if new is not None:
        params["new"] = new
    if ref.kind == "principal":
        params["principal_user_value"] = ref.principal_user_value
    return params


def _move_handler(conn: Connection, ref: Ref, old: str, new: str) -> ColumnResult:
    moved, kept = HANDLERS[ref.handler](conn, old, new)
    return ColumnResult(before=moved + kept, moved=moved, kept_conflict=kept)


def _settle(
    conn: Connection,
    update: sa.TextClause,
    params: dict[str, str],
    ctids: list[str],
    failed: IntegrityError | None = None,
) -> tuple[int, int, int]:
    if failed is None:
        try:
            with conn.begin_nested():
                return int(conn.execute(update, {**params, "ctids": ctids}).rowcount or 0), 0, 0
        except IntegrityError as error:
            failed = error
    if len(ctids) == 1:
        return (0, 1, 0) if is_conflict(failed) else (0, 0, 1)
    half = len(ctids) // 2
    first = _settle(conn, update, params, ctids[:half])
    second = _settle(conn, update, params, ctids[half:])
    return first[0] + second[0], first[1] + second[1], first[2] + second[2]


@every_test_run()
def move_ref(conn: Connection, ref: Ref, old: str, new: str) -> ColumnResult:
    if ref.kind == "handler":
        return _move_handler(conn, ref, old, new)
    table = quote(conn, ref.table)
    column = quote(conn, ref.column)
    match = _match(conn, ref)
    before = conn.execute(sa.text(f"SELECT count(*) FROM {table} WHERE {match}"), _params(ref, old)).scalar() or 0
    if before == 0:
        return ColumnResult(0, 0, 0)
    update = sa.text(f"UPDATE {table} SET {column} = :new WHERE {match}")
    try:
        with conn.begin_nested():
            moved = conn.execute(update, _params(ref, old, new)).rowcount
        return ColumnResult(before, moved, 0)
    except IntegrityError as error:
        failed = error
    ctids = [
        row[0] for row in conn.execute(sa.text(f"SELECT ctid::text FROM {table} WHERE {match}"), _params(ref, old))
    ]
    rows_update = sa.text(f"UPDATE {table} SET {column} = :new WHERE ctid = ANY(CAST(:ctids AS tid[])) AND {match}")
    moved, conflict, invalid = _settle(conn, rows_update, _params(ref, old, new), ctids, failed)
    return ColumnResult(before, moved, conflict, invalid)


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


@every_test_run()
def remaining(conn: Connection, refs: list[Ref], value: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for ref in refs:
        if ref.policy != "move" or not ref.countable:
            continue
        count = (
            conn.execute(
                sa.text(f"SELECT count(*) FROM {quote(conn, ref.table)} WHERE {_match(conn, ref)}"),
                _params(ref, value),
            ).scalar()
            or 0
        )
        counts[f"{ref.table}.{ref.column}"] = count
    return counts


def _like_escape(needle: str) -> str:
    return needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


NOT_SCANNED = -1
SCAN_COLUMN_TIMEOUT_MS = 5000
SCAN_BUDGET_SECONDS = 60.0


@every_test_run()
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
    deadline = time.monotonic() + SCAN_BUDGET_SECONDS
    for table, column in json_cols:
        if table == "audit_log" or table in exclude or f"{table}.{column}" in exclude:
            continue
        if time.monotonic() + SCAN_COLUMN_TIMEOUT_MS / 1000 > deadline:
            found[f"{table}.{column}"] = NOT_SCANNED
            continue
        cast = f"CAST({quote(conn, column)} AS text)"
        predicate = " OR ".join(f"{cast} ILIKE '%' || :{name} || '%' ESCAPE '\\'" for name in params)
        try:
            with conn.begin_nested() if conn.in_transaction() else conn.begin():
                conn.execute(sa.text(f"SET LOCAL statement_timeout = {SCAN_COLUMN_TIMEOUT_MS}"))
                count = conn.execute(
                    sa.text(f"SELECT count(*) FROM {quote(conn, table)} WHERE {predicate}"), params
                ).scalar()
        except OperationalError:
            found[f"{table}.{column}"] = NOT_SCANNED
            continue
        if count:
            found[f"{table}.{column}"] = count
    return found
