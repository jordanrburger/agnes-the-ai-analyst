from __future__ import annotations

from typing import Any

ROW_BATCH_SIZE = 10_000


def fetch_rows(cursor: Any, count: int) -> list:
    rows: list = []
    while len(rows) < count:
        batch = cursor.fetchmany(min(ROW_BATCH_SIZE, count - len(rows)))
        if not batch:
            break
        rows.extend(batch)
    return rows


def arrow_rows(table: Any, columns: list[str]) -> list[list]:
    rows: list[list] = []
    for batch in table.to_batches(max_chunksize=ROW_BATCH_SIZE):
        rows.extend([row.get(c) for c in columns] for row in batch.to_pylist())
    return rows
