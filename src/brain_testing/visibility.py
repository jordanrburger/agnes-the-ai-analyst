from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

import sqlalchemy as sa
from sqlalchemy.sql.elements import ColumnElement

from src.brain_testing.context import EVERY_RUN, RUN_ID_PATTERN, read_mode

PARAM = "brain_test_run"
_ALIAS = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _checked_run(run_id: str) -> str:
    if not RUN_ID_PATTERN.match(run_id):
        raise ValueError(f"not a Brain Score run id: {run_id!r}")
    return run_id


def visible(table: sa.FromClause) -> ColumnElement[bool]:
    column = table.c.test_run_id
    mode = read_mode()
    if mode is None:
        return column.is_(None)
    if mode == EVERY_RUN:
        return sa.or_(column.is_(None), column.is_not(None))
    return sa.or_(column.is_(None), column == mode)


def is_visible(test_run_id: str | None) -> bool:
    mode = read_mode()
    return test_run_id is None or mode == EVERY_RUN or test_run_id == mode


def visible_sql(alias: str) -> str:
    if not _ALIAS.match(alias):
        raise ValueError(f"not an SQL alias: {alias!r}")
    return (
        f"({alias}.test_run_id IS NULL OR {alias}.test_run_id = CAST(:{PARAM} AS text) "
        f"OR CAST(:{PARAM} AS text) = '{EVERY_RUN}')"
    )


def inline_visible_sql(alias: str) -> str:
    if not _ALIAS.match(alias):
        raise ValueError(f"not an SQL alias: {alias!r}")
    column = f"{alias}.test_run_id"
    mode = read_mode()
    if mode is None:
        return f"{column} IS NULL"
    if mode == EVERY_RUN:
        return f"({column} IS NULL OR {column} IS NOT NULL)"
    return f"({column} IS NULL OR {column} = '{_checked_run(mode)}')"


def with_run(params: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return {**(params or {}), PARAM: read_mode()}
