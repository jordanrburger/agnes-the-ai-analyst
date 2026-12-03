from __future__ import annotations

import re

import sqlalchemy as sa
from sqlalchemy.sql.elements import ColumnElement

from src.instance_mirror.entities import MARKER

_ALIAS = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_EXPR = re.compile(r"^(?:'[a-z_]+'|[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?)$")


def _checked(value: str, pattern: re.Pattern[str]) -> str:
    if not pattern.match(value):
        raise ValueError(f"not an SQL alias or column: {value!r}")
    return value


def _released(source: str, thread: str) -> str:
    return (
        "exists (select 1 from instance_mirror_samples ims "
        f"where ims.source = {_checked(source, _EXPR)} and ims.thread_id = {_checked(thread, _EXPR)})"
    )


def own_sql(alias: str | None = None, *, source: str | None = None, thread: str | None = None) -> str:
    column = f"{_checked(alias, _ALIAS)}.{MARKER}" if alias else MARKER
    if source is None or thread is None:
        return f"{column} is null"
    return f"({column} is null or {_released(source, thread)})"


def own_clause(
    table: sa.FromClause, *, source: ColumnElement | str | None = None, thread: ColumnElement | None = None
) -> ColumnElement[bool]:
    column = table.c[MARKER]
    if source is None or thread is None:
        return column.is_(None)
    source_value = sa.literal(source) if isinstance(source, str) else source
    samples = sa.table("instance_mirror_samples", sa.column("source"), sa.column("thread_id"))
    released = sa.exists().where(samples.c.source == source_value, samples.c.thread_id == thread)
    return sa.or_(column.is_(None), released)


def own_thread_sql(source: str, thread: str) -> str:
    return (
        "(not exists (select 1 from session_facets imf where imf.source = "
        f"{_checked(source, _EXPR)} and imf.thread_id = {_checked(thread, _EXPR)} and imf.{MARKER} is not null "
        "and imf.test_run_id is null) "
        f"or {_released(source, thread)})"
    )


def own_thread_clause(source: ColumnElement, thread: ColumnElement) -> ColumnElement[bool]:
    facets = sa.table(
        "session_facets", sa.column("source"), sa.column("thread_id"), sa.column(MARKER), sa.column("test_run_id")
    ).alias("imf")
    samples = sa.table("instance_mirror_samples", sa.column("source"), sa.column("thread_id"))
    copied = sa.exists().where(
        facets.c.source == source,
        facets.c.thread_id == thread,
        facets.c[MARKER].is_not(None),
        facets.c.test_run_id.is_(None),
    )
    released = sa.exists().where(samples.c.source == source, samples.c.thread_id == thread)
    return sa.or_(~copied, released)
