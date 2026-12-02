from __future__ import annotations

import contextlib
import contextvars
import itertools
from collections.abc import Callable, Iterable, Iterator
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

ROW_BATCH_SIZE = 10_000
DEFAULT_MAX_RESULT_BYTES = 268_435_456
RowCutoff = Literal["rows", "bytes"]
_NUMBER_CELL_BYTES = 13
_FIXED_CELL_BYTES: tuple[tuple[type, int], ...] = (
    (datetime, 35),
    (date, 13),
    (time, 18),
    (timedelta, 30),
    (UUID, 39),
    (Decimal, 24),
)


_budget: contextvars.ContextVar[int | None] = contextvars.ContextVar("result_bytes_budget", default=None)


@contextlib.contextmanager
def result_bytes_budget(limit: int) -> Iterator[None]:
    token = _budget.set(limit)
    try:
        yield
    finally:
        _budget.reset(token)


def max_result_bytes() -> int:
    configured = _configured_max_result_bytes()
    narrowed = _budget.get()
    return configured if narrowed is None else min(configured, narrowed)


def _configured_max_result_bytes() -> int:
    from app.instance_config import get_value

    raw = get_value("query", "max_result_bytes", default=DEFAULT_MAX_RESULT_BYTES)
    if isinstance(raw, bool):
        return DEFAULT_MAX_RESULT_BYTES
    try:
        limit = int(raw)
    except (TypeError, ValueError, OverflowError):
        return DEFAULT_MAX_RESULT_BYTES
    return limit if limit > 0 else DEFAULT_MAX_RESULT_BYTES


def _cell_bytes(value: Any) -> int:
    if isinstance(value, str):
        return len(value) + 3
    if value is None:
        return 5
    if isinstance(value, bool):
        return 6
    if isinstance(value, (int, float)):
        return _NUMBER_CELL_BYTES
    if isinstance(value, (bytes, bytearray, memoryview)):
        return 4 * len(value) + 3
    for kind, size in _FIXED_CELL_BYTES:
        if isinstance(value, kind):
            return size
    return len(str(value)) + 3


_BYTES_BY_TYPE: dict[type, int] = {
    type(None): 5,
    bool: 6,
    int: _NUMBER_CELL_BYTES,
    float: _NUMBER_CELL_BYTES,
    **dict(_FIXED_CELL_BYTES),
}


def _row_bytes(row: Iterable[Any]) -> int:
    size = 2
    for value in row:
        kind = type(value)
        if kind is str:
            size += len(value) + 3
        else:
            fixed = _BYTES_BY_TYPE.get(kind)
            size += _cell_bytes(value) if fixed is None else fixed
    return size


def capped_rows(fetch: Callable[[int], list], limit: int, max_bytes: int) -> tuple[list, RowCutoff | None]:
    if limit < 0:
        return [], "rows"
    rows: list = []
    size = 0
    widest = 0
    batch_size = 1 if max_bytes > 0 else ROW_BATCH_SIZE
    while True:
        batch = fetch(max(1, min(batch_size, limit + 1 - len(rows))))
        if not batch:
            return rows, None
        for row in batch:
            if len(rows) == limit:
                return rows, "rows"
            if max_bytes > 0:
                row_size = _row_bytes(row)
                size += row_size
                if size > max_bytes:
                    return rows, "bytes"
                widest = max(widest, row_size)
            rows.append(row)
        if max_bytes > 0:
            remaining = max_bytes - size
            fits = remaining // max(widest, 1) or remaining * len(rows) // max(size, 1)
            batch_size = min(ROW_BATCH_SIZE, 2 * len(batch), max(1, fits))


def cursor_rows(cursor: Any, limit: int, max_bytes: int) -> tuple[list, RowCutoff | None]:
    return capped_rows(cursor.fetchmany, limit, max_bytes)


def iter_rows(rows: Iterable[Any], limit: int, max_bytes: int) -> tuple[list, RowCutoff | None]:
    remaining = iter(rows)
    return capped_rows(lambda n: list(itertools.islice(remaining, n)), limit, max_bytes)


def arrow_rows(table: Any, limit: int, max_bytes: int) -> tuple[list[str], list, RowCutoff | None]:
    columns = list(table.column_names)
    offset = 0

    def fetch(n: int) -> list:
        nonlocal offset
        chunk = table.slice(offset, n)
        offset += chunk.num_rows
        return [[row.get(c) for c in columns] for row in chunk.to_pylist()]

    rows, cutoff = capped_rows(fetch, limit, max_bytes)
    return columns, rows, cutoff


def fetch_records(cursor: Any) -> list[dict]:
    rows = cursor.fetchall()
    columns = [desc[0] for desc in cursor.description or []]
    return [dict(zip(columns, row)) for row in rows]
