from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

QUEUE_KIND = "admin_queue"


def queue_roll_up_sql(table: str = "notifications") -> str:
    return f"({table}.kind = '{QUEUE_KIND}' AND {table}.event_key = '{QUEUE_KIND}:' || {table}.target_type)"


def backlog_roll_up_sql(table: str = "notifications") -> str:
    return (
        f"({table}.kind = '{QUEUE_KIND}' AND {table}.target_type = '{QUEUE_KIND}' "
        f"AND {table}.event_key = '{QUEUE_KIND}:' || {table}.target_id)"
    )


def roll_up_sql(table: str = "notifications") -> str:
    return f"COALESCE({queue_roll_up_sql(table)} OR {backlog_roll_up_sql(table)}, false)"


def is_roll_up(row: Mapping[str, Any]) -> bool:
    if row["kind"] != QUEUE_KIND:
        return False
    target_type, target_id, event_key = row.get("target_type"), row.get("target_id"), row["event_key"]
    if target_type and event_key == f"{QUEUE_KIND}:{target_type}":
        return True
    return target_type == QUEUE_KIND and bool(target_id) and event_key == f"{QUEUE_KIND}:{target_id}"


def asks_person(row: Mapping[str, Any], needs_you_kinds: Collection[str]) -> bool:
    return row["kind"] in needs_you_kinds and not is_roll_up(row)


def asks_person_sql(table: str, kinds_param: str) -> str:
    return f"({table}.kind = ANY(CAST(:{kinds_param} AS text[])) AND NOT {roll_up_sql(table)})"
