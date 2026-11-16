from __future__ import annotations

from collections.abc import Iterable
from typing import Any

MIN_SCOPED_FOLDERS = 3

MIN_SCOPED_SHARE = 0.5


def parent_path(path: str) -> str | None:
    segments = [segment for segment in path.split("/") if segment]
    if not segments:
        return None
    return "/".join(segments[:-1])


def ancestor_paths(path: str) -> list[str]:
    segments = [segment for segment in path.split("/") if segment]
    return ["/".join(segments[:i]) for i in range(1, len(segments))]


def proposal_for(
    *,
    parent_path: str,
    parent_scope_id: str,
    folder_ids: list[str],
    scopes_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    if parent_scope_id in scopes_by_id or not folder_ids:
        return None
    scoped = [scopes_by_id[folder_id] for folder_id in folder_ids if folder_id in scopes_by_id]
    if len(scoped) < MIN_SCOPED_FOLDERS or len(scoped) < MIN_SCOPED_SHARE * len(folder_ids):
        return None
    return {
        "parent_path": parent_path,
        "parent_scope_id": parent_scope_id,
        "scoped_folders": len(scoped),
        "folders": len(folder_ids),
        "collections": len({s.get("collection_id") for s in scoped if s.get("collection_id")}),
    }


async def parent_scope_proposals(
    token: str,
    drive_id: str,
    paths: Iterable[str],
    scopes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    from connectors.sharepoint.graph_client import (
        SharePointGraphError,
        get_item_by_path,
        list_item_children,
        list_root_children,
    )

    scopes_by_id = {
        str(s.get("source_scope_id")): s for s in scopes if isinstance(s, dict) and s.get("source_scope_id")
    }
    if drive_id in scopes_by_id:
        return []
    parents = sorted({p for p in (parent_path(path) for path in paths) if p is not None})
    proposals: list[dict[str, Any]] = []
    for parent in parents:
        try:
            if parent:
                parent_scope_id = (await get_item_by_path(token, drive_id, parent))["id"]
                children = await list_item_children(token, drive_id, parent_scope_id)
            else:
                parent_scope_id = drive_id
                children = await list_root_children(token, drive_id)
        except SharePointGraphError:
            continue
        proposal = proposal_for(
            parent_path=parent,
            parent_scope_id=parent_scope_id,
            folder_ids=[child["id"] for child in children if child.get("is_folder")],
            scopes_by_id=scopes_by_id,
        )
        if proposal is None:
            continue
        try:
            ancestor_ids = [(await get_item_by_path(token, drive_id, a))["id"] for a in ancestor_paths(parent)]
        except SharePointGraphError:
            continue
        if not any(ancestor_id in scopes_by_id for ancestor_id in ancestor_ids):
            proposals.append(proposal)
    return proposals


async def propose_parent_scopes(response: dict[str, Any], token: str, scopes: list[dict[str, Any]]) -> dict[str, Any]:
    from app.switches import switch_value

    if not switch_value("sharepoint_parent_scope_proposal"):
        return response
    entries = [*response["created"], *response["skipped"]]
    ids = {entry.get("source_scope_id") for entry in entries}
    drive_ids = sorted({str(s["drive_id"]) for s in scopes if s.get("source_scope_id") in ids and s.get("drive_id")})
    paths = [str(entry["path"]) for entry in entries]
    proposals: list[dict[str, Any]] = []
    for drive_id in drive_ids:
        proposals.extend(await parent_scope_proposals(token, drive_id, paths, scopes))
    response["parent_scope_proposals"] = proposals
    return response
