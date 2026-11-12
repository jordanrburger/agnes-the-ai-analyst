from __future__ import annotations

import logging
from typing import Any

from connectors.keboola.storage_api import KeboolaStorageClient, normalize_source_table

logger = logging.getLogger(__name__)


def full_table_id(row: dict[str, Any]) -> str | None:
    bucket = row.get("bucket") or ""
    source_table = row.get("source_table") or row.get("name")
    if not bucket and "." in (row.get("id") or ""):
        bucket, source_table = row["id"].rsplit(".", 1)
    if not bucket or not source_table:
        return None
    return f"{bucket}.{normalize_source_table(bucket, source_table)}"


def table_sizes(url: str, token: str) -> dict[str, int]:
    try:
        tables = KeboolaStorageClient(url=url, token=token).list_tables()
    except Exception as exc:
        logger.warning(
            "Keboola table size probe failed (%s); the disk guard falls back to the floor", type(exc).__name__
        )
        return {}
    sizes: dict[str, int] = {}
    for table in tables:
        size = table.get("dataSizeBytes") if isinstance(table, dict) else None
        try:
            size = int(size)
        except (TypeError, ValueError):
            continue
        if size >= 0 and table.get("id"):
            sizes[table["id"]] = size
    return sizes
