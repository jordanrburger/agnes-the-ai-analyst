from __future__ import annotations

import itertools
from collections.abc import Callable, Iterable
from typing import Any

ROW_BATCH_SIZE = 10_000
DEFAULT_MAX_RESULT_BYTES = 268_435_456
_NUMBER_CELL_BYTES = 13


def max_result_bytes() -> int:
    from app.instance_config import get_value

    raw = get_value("query", "max_result_bytes", default=DEFAULT_MAX_RESULT_BYTES)
    if isinstance(raw, bool):
        return DEFAULT_MAX_RESULT_BYTES
    try:
        limit = int(raw)
    except (TypeError, ValueError):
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
    return len(str(value)) + 3


def _row_bytes(row: Iterable[Any]) -> int:
    return 2 + sum(_cell_bytes(v) for v in row)


def capped_rows(fetch: Callable[[int], list], limit: int, max_bytes: int) -> tuple[list, bool]:
    rows: list = []
    size = 0
    widest = 0
    batch_size = 1 if max_bytes > 0 else ROW_BATCH_SIZE
    while True:
        batch = fetch(max(1, min(batch_size, limit + 1 - len(rows))))
        if not batch:
            return rows, False
        for row in batch:
            if len(rows) == limit:
                return rows, True
            if max_bytes > 0:
                row_size = _row_bytes(row)
                size += row_size
                if size > max_bytes:
                    return rows, True
                widest = max(widest, row_size)
            rows.append(row)
        if max_bytes > 0:
            batch_size = min(ROW_BATCH_SIZE, 2 * len(batch), max(1, (max_bytes - size) // max(widest, 1)))


def cursor_rows(cursor: Any, limit: int, max_bytes: int) -> tuple[list, bool]:
    return capped_rows(cursor.fetchmany, limit, max_bytes)


def iter_rows(rows: Iterable[Any], limit: int, max_bytes: int) -> tuple[list, bool]:
    remaining = iter(rows)
    return capped_rows(lambda n: list(itertools.islice(remaining, n)), limit, max_bytes)


def arrow_rows(table: Any, limit: int, max_bytes: int) -> tuple[list[str], list, bool]:
    columns = list(table.column_names)
    offset = 0

    def fetch(n: int) -> list:
        nonlocal offset
        chunk = table.slice(offset, n)
        offset += chunk.num_rows
        return [[row.get(c) for c in columns] for row in chunk.to_pylist()]

    rows, truncated = capped_rows(fetch, limit, max_bytes)
    return columns, rows, truncated
