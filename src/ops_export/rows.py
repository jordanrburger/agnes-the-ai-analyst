from __future__ import annotations

import csv
import gzip
import io
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

NO_KEY = "n/a"
TEXT_TYPES = frozenset({"text", "character varying", "character"})
RECENT_SUFFIXES = ("_recent", "_active")
REPLACE_SUFFIX = "_active"
WINDOWED_RECENT_SUFFIX = "_recent"
TIME_COLUMNS = ("created_at", "started_at", "timestamp", "updated_at")

SNAPSHOT = "snapshot"
DAILY = "daily"
LIST = "list"

STATUS_TABLE = "export_status"
ROUTING_TABLE = "llm_routes"

INSTANCE_TABLES = (
    "instance_version",
    "instance_health",
    "instance_chat",
    "instance_switches",
    "memory_impact",
    "memory_impact_nodes",
    "llm_routes",
    "graph_size",
    "graph_coverage",
    "graph_onboarding",
    "graph_reads_daily",
    "fast_path_daily",
    "search_index",
    "change_events_daily",
    "change_events_recent",
    STATUS_TABLE,
)


def table_kind(primary_key: Sequence[str]) -> str:
    if "as_of" in primary_key:
        return SNAPSHOT
    if "day" in primary_key:
        return DAILY
    return LIST


def is_recent_table(table: str) -> bool:
    return table.endswith(RECENT_SUFFIXES)


def is_replace_table(table: str) -> bool:
    return table.endswith(REPLACE_SUFFIX)


def is_windowed_recent_table(table: str) -> bool:
    return table.endswith(WINDOWED_RECENT_SUFFIX)


def time_column(columns: Sequence[Mapping[str, str]]) -> str | None:
    names = {column["name"] for column in columns}
    return next((name for name in TIME_COLUMNS if name in names), None)


def view_table_name(view: str) -> str:
    return view.removeprefix("ops_")


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        moment = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return moment.astimezone(UTC).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value)


def build_csv(
    destination_columns: Sequence[str],
    primary_key: Sequence[str],
    view_columns: Sequence[Mapping[str, str]],
    rows: Sequence[Mapping[str, Any]],
    *,
    instance: str,
    captured_at: datetime,
    as_of: date,
) -> tuple[bytes, int]:
    text_columns = {c["name"] for c in view_columns if c["type"] in TEXT_TYPES}
    key_fills = {name for name in primary_key if name in text_columns}
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(destination_columns)
    for row in rows:
        values: list[str] = []
        for name in destination_columns:
            if name == "instance":
                values.append(instance)
            elif name == "captured_at":
                values.append(_cell(captured_at))
            elif name == "as_of" and name not in row:
                values.append(as_of.isoformat())
            elif name in row:
                cell = _cell(row[name])
                values.append(NO_KEY if cell == "" and name in key_fills and row[name] is None else cell)
            else:
                values.append("")
        writer.writerow(values)
    data = out.getvalue().encode("utf-8")
    return gzip.compress(data), len(rows)
