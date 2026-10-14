from __future__ import annotations

from collections.abc import Iterable

from src.sharepoint_access.scope import sp_enforced_now


def sharepoint_collections_in_reach(collection_ids: Iterable[str] | None) -> list[dict[str, str]]:
    ids = sorted(set(collection_ids or ()))
    if not ids or not sp_enforced_now():
        return []
    from src.repositories import sp_origin_repo

    return sp_origin_repo().sharepoint_collections(ids)


def agent_sharepoint_collections(agent_id: str | None) -> list[dict[str, str]]:
    from src.repositories import use_pg

    if not agent_id or not use_pg():
        return []
    from app.resource_types import ResourceType
    from src.agent_scope_intersection import resolve_agent_authority
    from src.repositories import sp_origin_repo

    reach = sorted(resolve_agent_authority(agent_id).get(ResourceType.COLLECTION.value, frozenset()))
    if not reach:
        return []
    documents = "readable" if sp_enforced_now() else "all"
    return [{**c, "documents": documents} for c in sp_origin_repo().sharepoint_collections(reach)]
