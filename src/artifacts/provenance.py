from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Any

REMOTE_TABLE = "remote_table"
PROVENANCE_UNKNOWN = "provenance_unknown"


def _aware(value: Any) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _unresolved(table_id: str, reason: str) -> dict[str, Any]:
    return {"table_id": table_id, "unverified": reason}


def read_versions(
    table_ids: Iterable[str],
    registry_rows: Iterable[dict[str, Any]],
    *,
    fetch_state: Callable[[str], dict[str, Any] | None] | None = None,
) -> dict[str, dict[str, Any]]:
    from src.sync_state_key import fetch_sync_state_row_for_registry_row

    if fetch_state is None:
        from src.repositories import sync_state_repo

        fetch_state = sync_state_repo().get_table_state
    by_id = {str(row.get("id") or ""): row for row in registry_rows}
    found: dict[str, dict[str, Any]] = {}
    for table_id in dict.fromkeys(str(t) for t in table_ids):
        row = by_id.get(table_id)
        if row is None:
            found[table_id] = _unresolved(table_id, PROVENANCE_UNKNOWN)
            continue
        if str(row.get("query_mode") or "").lower() == "remote":
            found[table_id] = _unresolved(table_id, REMOTE_TABLE)
            continue
        try:
            state = fetch_sync_state_row_for_registry_row(row, fetch_state, accept_unknown_by_id=False)
        except Exception:  # noqa: BLE001
            state = None
        version = (state or {}).get("hash")
        as_of = _aware((state or {}).get("last_sync"))
        if not version or as_of is None:
            found[table_id] = _unresolved(table_id, PROVENANCE_UNKNOWN)
            continue
        found[table_id] = {"table_id": table_id, "version": str(version), "as_of": as_of.isoformat()}
    return found


def pinned_through_run(before: dict[str, dict[str, Any]], after: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for table_id, first in before.items():
        second = after.get(table_id)
        if "unverified" in first:
            out.append(first)
        elif second is None or "unverified" in second:
            out.append(second or _unresolved(table_id, PROVENANCE_UNKNOWN))
        elif (first["version"], first["as_of"]) != (second["version"], second["as_of"]):
            out.append(_unresolved(table_id, PROVENANCE_UNKNOWN))
        else:
            out.append(first)
    return out


def summarize(entries: list[dict[str, Any]]) -> tuple[str | None, str | None]:
    reasons = [e["unverified"] for e in entries if "unverified" in e]
    stamps = [e["as_of"] for e in entries if "as_of" in e]
    data_as_of = min(stamps, key=lambda s: datetime.fromisoformat(s)) if stamps else None
    if not entries:
        return None, PROVENANCE_UNKNOWN
    if REMOTE_TABLE in reasons:
        return data_as_of, REMOTE_TABLE
    if reasons:
        return data_as_of, PROVENANCE_UNKNOWN
    return data_as_of, None
