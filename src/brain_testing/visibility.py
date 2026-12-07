from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

import sqlalchemy as sa
from sqlalchemy.sql.elements import ColumnElement

from src.brain_testing.context import EVERY_RUN, RUN_ID_PATTERN, read_mode
from src.brain_testing.tagged_tables import SHADOWED_TABLES

PARAM = "brain_test_run"
SHADOW_ALIAS = "brain_test_shadow"
_ALIAS = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _checked_run(run_id: str) -> str:
    if not RUN_ID_PATTERN.match(run_id):
        raise ValueError(f"not a Brain Score run id: {run_id!r}")
    return run_id


def _checked_alias(alias: str) -> str:
    if not _ALIAS.match(alias):
        raise ValueError(f"not an SQL alias: {alias!r}")
    return alias


def _base_name(table: sa.FromClause) -> str:
    while hasattr(table, "element"):
        table = table.element
    return str(getattr(table, "name", ""))


def _shadowed(table: str | None) -> bool:
    if table is None:
        return False
    if table not in SHADOWED_TABLES:
        raise ValueError(f"{table} has no shadows")
    return True


def visible(table: sa.FromClause) -> ColumnElement[bool]:
    column = table.c.test_run_id
    mode = read_mode()
    shadowed = _base_name(table) in SHADOWED_TABLES
    if mode is None:
        return sa.and_(column.is_(None), table.c.shadow_of.is_(None)) if shadowed else column.is_(None)
    if mode == EVERY_RUN:
        return sa.or_(column.is_(None), column.is_not(None))
    if not shadowed:
        return sa.or_(column.is_(None), column == mode)
    shadow = sa.table(
        _base_name(table), sa.column("shadow_of"), sa.column("test_run_id"), schema=getattr(table, "schema", None)
    ).alias(SHADOW_ALIAS)
    replaced = sa.exists().where(shadow.c.shadow_of == table.c.id, shadow.c.test_run_id == mode)
    return sa.or_(sa.and_(column.is_(None), ~replaced), column == mode)


def is_visible(test_run_id: str | None) -> bool:
    mode = read_mode()
    return test_run_id is None or mode == EVERY_RUN or test_run_id == mode


def visible_sql(alias: str, table: str | None = None) -> str:
    _checked_alias(alias)
    run = f"CAST(:{PARAM} AS text)"
    gate = f"({alias}.test_run_id IS NULL OR {alias}.test_run_id = {run} OR {run} = '{EVERY_RUN}')"
    if not _shadowed(table):
        return gate
    return (
        f"({gate} AND ({alias}.test_run_id IS NOT NULL OR {run} = '{EVERY_RUN}' "
        f"OR NOT EXISTS (SELECT 1 FROM {table} {SHADOW_ALIAS} WHERE {SHADOW_ALIAS}.shadow_of = {alias}.id "
        f"AND {SHADOW_ALIAS}.test_run_id IS NOT DISTINCT FROM {run})))"
    )


def inline_visible_sql(alias: str, table: str | None = None) -> str:
    _checked_alias(alias)
    column = f"{alias}.test_run_id"
    mode = read_mode()
    shadowed = _shadowed(table)
    if mode is None:
        return f"({column} IS NULL AND {alias}.shadow_of IS NULL)" if shadowed else f"{column} IS NULL"
    if mode == EVERY_RUN:
        return f"({column} IS NULL OR {column} IS NOT NULL)"
    run = _checked_run(mode)
    if not shadowed:
        return f"({column} IS NULL OR {column} = '{run}')"
    return (
        f"(({column} IS NULL AND NOT EXISTS (SELECT 1 FROM {table} {SHADOW_ALIAS} "
        f"WHERE {SHADOW_ALIAS}.shadow_of = {alias}.id AND {SHADOW_ALIAS}.test_run_id = '{run}')) "
        f"OR {column} = '{run}')"
    )


def with_run(params: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return {**(params or {}), PARAM: read_mode()}
