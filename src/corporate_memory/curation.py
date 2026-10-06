from __future__ import annotations

from collections.abc import Sequence

from app.auth.access import is_user_admin
from app.resource_types import ResourceType
from src.repositories import resource_grants_repo


def curated_domain_ids(user: dict) -> set[str] | None:
    if is_user_admin(user["id"]):
        return None
    return set(resource_grants_repo().list_resource_ids_for_user(user["id"], ResourceType.MEMORY_DOMAIN_CURATION.value))


def may_decide(user: dict, domain_ids: Sequence[str]) -> bool:
    curated = curated_domain_ids(user)
    if curated is None:
        return True
    wanted = set(domain_ids)
    return bool(wanted) and wanted <= curated
