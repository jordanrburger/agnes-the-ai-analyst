from __future__ import annotations

from collections.abc import Iterable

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
