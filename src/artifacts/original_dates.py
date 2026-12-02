from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from src.artifacts import page_tree

EFFECTIVE_CREATED_SQL = "COALESCE(p.original_created_at, p.created_at)"
EFFECTIVE_UPDATED_SQL = "COALESCE(p.last_edited_at, p.original_updated_at, p.updated_at)"
CONTENT_EDITED_SQL = (
    "GREATEST(hv.finalized_at, (SELECT max(cp.updated_at) FROM artifact_pages cp "
    "WHERE cp.artifact_id = p.id AND cp.kind = 'page' AND cp.head_version IS NOT NULL), p.created_at)"
)


def enabled() -> bool:
    return page_tree.enabled()


def imported_first(row: Mapping[str, Any]) -> bool:
    return enabled() and (row.get("original_created_at") is not None or row.get("original_updated_at") is not None)


def created_sql() -> str:
    return EFFECTIVE_CREATED_SQL if enabled() else "p.created_at"


def updated_sql() -> str:
    return EFFECTIVE_UPDATED_SQL if enabled() else "p.updated_at"


CONTENT_EDITED_ROW_SQL = (
    "(SELECT GREATEST((SELECT v.finalized_at FROM artifact_versions v "
    "WHERE v.artifact_id = o.aid AND v.number = o.head), (SELECT max(cp.updated_at) FROM artifact_pages cp "
    "WHERE cp.artifact_id = o.aid AND cp.kind = 'page' AND cp.head_version IS NOT NULL), o.made) "
    "FROM (SELECT id AS aid, head_version AS head, created_at AS made) o)"
)


def content_updated_sql(content: str = CONTENT_EDITED_SQL) -> str:
    if enabled():
        return f"COALESCE(p.last_edited_at, p.original_updated_at, {content})"
    return content


def effective_created(row: Mapping[str, Any], on: bool | None = None) -> datetime | None:
    if (enabled() if on is None else on) and row.get("original_created_at") is not None:
        return row["original_created_at"]
    return row.get("created_at")


def effective_updated(row: Mapping[str, Any], on: bool | None = None) -> datetime | None:
    if enabled() if on is None else on:
        for key in ("last_edited_at", "original_updated_at"):
            if row.get(key) is not None:
                return row[key]
    return row.get("content_edited_at") or row.get("updated_at")


def with_effective(row: dict[str, Any], on: bool | None = None) -> dict[str, Any]:
    row["effective_created_at"] = effective_created(row, on)
    row["effective_updated_at"] = effective_updated(row, on)
    return row
