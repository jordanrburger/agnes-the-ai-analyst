from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from src.repositories import (
    extraction_runs_repo,
    sharepoint_collection_consolidation_repo,
    sharepoint_connection_merge_repo,
    source_connections_repo,
)
from src.repositories.sharepoint_collection_consolidation_pg import ConsolidationConflict


def connection_scopes(row: dict[str, Any]) -> list[dict[str, Any]]:
    scopes = (row.get("config") or {}).get("scopes")
    return list(scopes) if isinstance(scopes, list) else []


def apply_collection_fold(
    *, family_rows: list[dict[str, Any]], source_ids: list[str], target_id: str
) -> tuple[dict[str, int], int]:
    summary = sharepoint_collection_consolidation_repo().consolidate(source_ids=source_ids, target_id=target_id)
    repointed = 0
    for row in family_rows:
        scopes = connection_scopes(row)
        changed = False
        for scope in scopes:
            if scope.get("collection_id") in source_ids:
                scope["collection_id"] = target_id
                repointed += 1
                changed = True
        if changed:
            source_connections_repo().update(row["id"], config={**(row.get("config") or {}), "scopes": scopes})
    return summary, repointed


def apply_split_merge(
    *,
    owner: dict[str, Any],
    sibling_rows: list[dict[str, Any]],
    moved_scopes_by_sibling: dict[str, list[dict[str, Any]]],
    source_ids: list[str],
    target_id: str,
    target_name: str | None,
) -> tuple[dict[str, int], dict[str, dict[str, Any]], dict[str, int]]:
    connection_id = owner["id"]
    sibling_ids = [sibling["id"] for sibling in sibling_rows]
    now_iso = datetime.now(timezone.utc).isoformat()
    progress = {
        "status": "in_progress",
        "sibling_ids": sibling_ids,
        "target_collection_id": target_id,
        "target_name": target_name,
        "at": now_iso,
    }
    connections = source_connections_repo()
    previous_config = owner.get("config") or {}
    owner_config = {**previous_config, "split_merge": progress}
    connections.update(connection_id, config=owner_config)

    summary: dict[str, int] = {}
    if source_ids:
        consolidation = sharepoint_collection_consolidation_repo()
        try:
            summary = consolidation.consolidate(source_ids=source_ids, target_id=target_id)
        except ConsolidationConflict:
            connections.update(connection_id, config=previous_config)
            raise

    state_diagnostics = sharepoint_connection_merge_repo().apply(target_id=connection_id, sibling_ids=sibling_ids)

    extraction_runs = extraction_runs_repo()
    runs_repointed = {
        sibling_id: extraction_runs.repoint_connection(from_connection_id=sibling_id, to_connection_id=connection_id)
        for sibling_id in sibling_ids
    }

    merged_scopes = connection_scopes(owner)
    for sibling_id in sibling_ids:
        merged_scopes.extend(moved_scopes_by_sibling[sibling_id])
    for scope in merged_scopes:
        if scope.get("collection_id") in source_ids:
            scope["collection_id"] = target_id
    connections.update(connection_id, config={**owner_config, "scopes": merged_scopes})

    for sibling in sibling_rows:
        sibling_config = {
            **(sibling.get("config") or {}),
            "scopes": [],
            "merged_into": {"connection_id": connection_id, "at": now_iso},
        }
        connections.update(sibling["id"], config=sibling_config)

    connections.config_transform_key(
        connection_id, "split_merge", lambda current: {**(current or progress), "status": "done"}
    )
    return summary, state_diagnostics, runs_repointed
