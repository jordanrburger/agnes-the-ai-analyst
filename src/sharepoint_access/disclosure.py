from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from src.sharepoint_access.scope import sp_enforced_now

DOCUMENTS_ALL = "all"
DOCUMENTS_READABLE = "readable"


def sharepoint_collections_in_reach(collection_ids: Iterable[str] | None) -> list[dict[str, str]]:
    from src.repositories import sp_origin_repo, use_pg

    ids = sorted(set(collection_ids or ()))
    if not ids or not use_pg():
        return []
    documents = DOCUMENTS_READABLE if sp_enforced_now() else DOCUMENTS_ALL
    return [{**c, "documents": documents} for c in sp_origin_repo().sharepoint_collections(ids)]


def agent_sharepoint_collections_for(
    agent_rows: Iterable[dict[str, Any]], scope_by_agent: dict[str, list[dict[str, Any]]]
) -> dict[str, list[dict[str, str]]]:
    from app.resource_types import ResourceType
    from src.agent_scope_intersection import reach_resolver, resolve_agent_authority
    from src.repositories import sp_origin_repo, use_pg

    rows = [r for r in agent_rows if r.get("id")]
    if not rows or not use_pg():
        return {}
    reach = reach_resolver()
    ids_by_agent = {
        r["id"]: resolve_agent_authority(
            r["id"],
            agent_row=r,
            scope_by_agent=scope_by_agent,
            reach=reach,
            only=frozenset({ResourceType.COLLECTION.value}),
        ).get(ResourceType.COLLECTION.value, frozenset())
        for r in rows
    }
    wanted = set().union(*ids_by_agent.values())
    if not wanted:
        return {}
    documents = DOCUMENTS_READABLE if sp_enforced_now() else DOCUMENTS_ALL
    named = sp_origin_repo().sharepoint_collections(wanted)
    return {
        agent_id: [{**c, "documents": documents} for c in named if c["id"] in ids]
        for agent_id, ids in ids_by_agent.items()
        if ids
    }


def agent_sharepoint_collections(agent_id: str | None) -> list[dict[str, str]]:
    if not agent_id:
        return []
    from app.resource_types import ResourceType
    from src.agent_scope_intersection import resolve_agent_authority

    return sharepoint_collections_in_reach(
        resolve_agent_authority(agent_id).get(ResourceType.COLLECTION.value, frozenset())
    )


def collection_reach_phrase(documents: str) -> str:
    if documents == DOCUMENTS_ALL:
        return "all documents in the collection"
    return "only the documents you can open in SharePoint"
