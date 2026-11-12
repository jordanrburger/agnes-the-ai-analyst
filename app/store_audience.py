from __future__ import annotations

from dataclasses import dataclass
from typing import Any

STORE_PAGE = 500
NOT_PRIVATE_STATUSES = ["approved"]


@dataclass(frozen=True)
class StoreAudience:
    statuses: list[str] | None
    owner_id: str | None = None
    granted_ids: tuple[str, ...] = ()


def admin_listing_scope(user: dict, conn: Any = None) -> tuple[list[str] | None, str | None]:
    from app.auth.super_admin import user_reaches_private_content

    if user_reaches_private_content(user["id"], conn):
        return None, None
    return NOT_PRIVATE_STATUSES, user["id"]


def store_audience(user: dict, conn: Any = None, *, owner: str | None = None) -> StoreAudience:
    from app.api.store import granted_entity_readable
    from app.auth.access import granted_store_entity_ids
    from app.auth.elevation import admin_reach
    from src.repositories import store_entities_repo

    if owner and owner == user["id"]:
        return StoreAudience(statuses=None)
    if admin_reach(user, conn):
        statuses, own = admin_listing_scope(user, conn)
        return StoreAudience(statuses=statuses, owner_id=own)
    granted = tuple(
        sorted(
            entity_id
            for entity_id in granted_store_entity_ids(user["id"], conn)
            if granted_entity_readable(store_entities_repo().get(entity_id))
        )
    )
    return StoreAudience(statuses=["approved"], owner_id=user["id"], granted_ids=granted)


def _ids_of_type(entity_type: str, audience: StoreAudience) -> set[str]:
    from src.repositories import store_entities_repo

    repo = store_entities_repo()
    found: set[str] = set()
    skip = 0
    while True:
        rows, total = repo.list(
            skip=skip,
            limit=STORE_PAGE,
            type=entity_type,
            visibility_status=audience.statuses,
            include_owner_id=audience.owner_id,
            include_ids=list(audience.granted_ids),
        )
        found.update(str(row["id"]) for row in rows)
        skip += len(rows)
        if not rows or skip >= total:
            return found


def readable_store_entity_ids(principal: Any, entity_type: str) -> frozenset[str]:
    from app.auth.session_principal import PRINCIPAL_TYPES
    from app.resource_types import ResourceType
    from src.agent_scope_intersection import agent_scope_filter

    if isinstance(principal, PRINCIPAL_TYPES):
        intersection: dict[str, frozenset[str]] = getattr(principal, "intersection", {})
        allowed = frozenset(intersection.get(ResourceType.STORE_ENTITY.value, frozenset()))
        agent_id = getattr(principal, "agent_id", None)
        scoped = agent_scope_filter(agent_id, "plugins_mode", "plugin") if agent_id else None
        approved = _ids_of_type(entity_type, StoreAudience(statuses=["approved"]))
        return allowed & approved if scoped is None else allowed & approved & scoped
    if not principal.get("id"):
        return frozenset()
    return frozenset(_ids_of_type(entity_type, store_audience(principal)))
