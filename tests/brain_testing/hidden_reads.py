from __future__ import annotations

import functools
import re
import traceback
from collections.abc import Iterator
from typing import Any

import sqlalchemy as sa
import sqlglot
from sqlglot import exp

from src.brain_testing.context import sees_every_run
from src.brain_testing.tagged_tables import GATED_TABLES, SHADOWED_TABLES

_GATED = frozenset(GATED_TABLES)
_MENTIONS = re.compile(r"\b(" + "|".join(sorted(_GATED, key=len, reverse=True)) + r")\b")
_FOUND: list[str] | None = None


def _direct_tables(select: exp.Select) -> list[exp.Table]:
    found: list[exp.Table] = []
    source = select.args.get("from") or select.args.get("from_")
    if source is not None and isinstance(source.this, exp.Table):
        found.append(source.this)
    for join in select.args.get("joins") or []:
        if isinstance(join.this, exp.Table):
            found.append(join.this)
    return found


def _gated(select: exp.Select, alias: str, only_source: bool) -> bool:
    for column in select.find_all(exp.Column):
        if column.name != "test_run_id":
            continue
        if column.table == alias or (not column.table and only_source):
            return True
    return False


def _sees_shadows(select: exp.Select) -> bool:
    return any(column.name == "shadow_of" for column in select.find_all(exp.Column))


def _reads_real_rows(select: exp.Select, alias: str, only_source: bool) -> bool:
    for check in select.find_all(exp.Is):
        column = check.this
        if (
            not isinstance(column, exp.Column)
            or column.name != "test_run_id"
            or not isinstance(check.expression, exp.Null)
        ):
            continue
        if column.table == alias or (not column.table and only_source):
            return True
    return False


def _reads_nothing(select: exp.Select) -> bool:
    where = select.args.get("where")
    if where is None:
        return False
    condition = where.this
    parts = condition.flatten() if isinstance(condition, exp.And) else [condition]
    return any(isinstance(part, exp.Boolean) and part.this is False for part in parts)


@functools.lru_cache(maxsize=50000)
def ungated_tables(sql: str) -> tuple[str, ...]:
    if not _MENTIONS.search(sql):
        return ()
    try:
        trees = sqlglot.parse(sql, read="postgres")
    except sqlglot.errors.ParseError:
        return ()
    missing: set[str] = set()
    for tree in trees:
        if tree is None:
            continue
        for select in tree.find_all(exp.Select):
            if _reads_nothing(select):
                continue
            tables = _direct_tables(select)
            for table in tables:
                if table.name in _GATED and not _gated(select, table.alias_or_name, len(tables) == 1):
                    missing.add(table.name)
                elif (
                    table.name in SHADOWED_TABLES
                    and _reads_real_rows(select, table.alias_or_name, len(tables) == 1)
                    and not _sees_shadows(select)
                ):
                    missing.add(f"{table.name} (shadows)")
    return tuple(sorted(missing))


def _call_site() -> str | None:
    for frame in reversed(traceback.extract_stack()[:-3]):
        path = frame.filename.replace("\\", "/")
        if "site-packages" in path or "/brain_testing/" in path:
            continue
        if "/tests/" in path:
            return None
        for root in ("/src/", "/app/", "/services/", "/connectors/", "/cli/"):
            if root in path:
                return f"{root.strip('/')}/{path.split(root, 1)[1]}:{frame.lineno} ({frame.name})"
    return None


def _record(conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool) -> None:
    if _FOUND is None or conn.dialect.name != "postgresql" or sees_every_run():
        return
    missing = ungated_tables(statement)
    if not missing:
        return
    site = _call_site()
    if site is not None:
        _FOUND.append(f"{site} reads {', '.join(missing)} without the test-run gate")


def install() -> None:
    if not sa.event.contains(sa.engine.Engine, "before_cursor_execute", _record):
        sa.event.listen(sa.engine.Engine, "before_cursor_execute", _record)


def watch() -> Iterator[list[str]]:
    global _FOUND
    _FOUND = []
    try:
        yield _FOUND
    finally:
        _FOUND = None
