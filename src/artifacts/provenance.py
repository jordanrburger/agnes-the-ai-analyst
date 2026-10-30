from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.utils import LocalParquetIndex

REMOTE_TABLE = "remote_table"
PROVENANCE_UNKNOWN = "provenance_unknown"
SCOPE_UNKNOWN = "scope_unknown"


def scope_status(evidence: dict[str, Any]) -> str | None:
    scope = evidence.get("execution_scope")
    if not isinstance(scope, dict) or "scoped" not in scope:
        return None
    return "verified_narrowed" if scope["scoped"] else "verified"


def _aware(value: Any) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def table_files(row: dict[str, Any], *, parquet_index: LocalParquetIndex | None = None) -> list[list[Any]] | None:
    from app.utils import resolve_local_layout_target

    try:
        target = resolve_local_layout_target(
            str(row.get("name") or row.get("id")), row.get("source_type"), parquet_index=parquet_index
        )
        if target is None:
            return None
        paths = [target] if target.is_file() else sorted(target.rglob("*.parquet"))
        files = []
        for path in paths:
            stat = path.stat()
            files.append([str(path), stat.st_ino, stat.st_size, stat.st_mtime_ns])
    except OSError:
        return None
    return files or None


def _unresolved(table_id: str, reason: str) -> dict[str, Any]:
    return {"table_id": table_id, "unverified": reason}


def unknown_versions(table_ids: list[str]) -> dict[str, dict[str, Any]]:
    return {table_id: _unresolved(table_id, PROVENANCE_UNKNOWN) for table_id in table_ids}


def read_versions(
    table_ids: Iterable[str],
    registry_rows: Iterable[dict[str, Any]],
    *,
    fetch_state: Callable[[str], dict[str, Any] | None] | None = None,
) -> dict[str, dict[str, Any]]:
    from app.utils import LocalParquetIndex
    from src.sync_state_key import fetch_sync_state_row_for_registry_row

    if fetch_state is None:
        from src.repositories import sync_state_repo

        fetch_state = sync_state_repo().get_table_state
    by_id = {str(row.get("id") or ""): row for row in registry_rows}
    found: dict[str, dict[str, Any]] = {}
    parquet_index = LocalParquetIndex()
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
        files = table_files(row, parquet_index=parquet_index)
        if not files or max(f[3] for f in files) > int(as_of.timestamp() * 1_000_000_000):
            found[table_id] = _unresolved(table_id, PROVENANCE_UNKNOWN)
            continue
        digest = hashlib.sha256(json.dumps(files).encode("utf-8")).hexdigest()
        found[table_id] = {"table_id": table_id, "version": str(version), "as_of": as_of.isoformat(), "files": digest}
    return found


def pinned_through_run(before: dict[str, dict[str, Any]], after: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for table_id, first in before.items():
        second = after.get(table_id)
        if "unverified" in first:
            out.append(first)
        elif second is None or "unverified" in second:
            out.append(second or _unresolved(table_id, PROVENANCE_UNKNOWN))
        elif (first["version"], first["files"]) != (second["version"], second["files"]):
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
