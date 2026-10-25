from __future__ import annotations

import itertools
from collections.abc import Callable, Iterable
from typing import Any

ROW_BATCH_SIZE = 10_000
DEFAULT_MAX_RESULT_BYTES = 268_435_456
_FIRST_BATCH_SIZE = 100
_NON_TEXT_CELL_BYTES = 24


def max_result_bytes() -> int:
    from app.instance_config import get_value

    raw = get_value("query", "max_result_bytes", default=DEFAULT_MAX_RESULT_BYTES)
    try:
        limit = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_MAX_RESULT_BYTES
    return limit if limit > 0 else DEFAULT_MAX_RESULT_BYTES


def _cell_bytes(value: Any) -> int:
    if isinstance(value, str):
        return len(value) + 3
    if isinstance(value, (bytes, bytearray, memoryview)):
        return 4 * len(value) + 3
    if isinstance(value, (list, tuple, dict, set)):
        return len(str(value)) + 3
    return _NON_TEXT_CELL_BYTES


def _row_bytes(row: Iterable[Any]) -> int:
    return 2 + sum(_cell_bytes(v) for v in row)


def capped_rows(fetch: Callable[[int], list], limit: int, max_bytes: int) -> tuple[list, bool]:
    rows: list = []
    size = 0
    batch_size = _FIRST_BATCH_SIZE if max_bytes > 0 else ROW_BATCH_SIZE
    while True:
        batch = fetch(max(1, min(batch_size, limit + 1 - len(rows))))
        if not batch:
            return rows, False
        for row in batch:
            if len(rows) == limit:
                return rows, True
            if max_bytes > 0:
                size += _row_bytes(row)
                if size > max_bytes:
                    return rows, True
            rows.append(row)
        if max_bytes > 0:
            batch_size = min(ROW_BATCH_SIZE, max(1, (max_bytes - size) * len(rows) // max(size, 1)))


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
