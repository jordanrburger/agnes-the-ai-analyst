from __future__ import annotations

from app.auth.access import is_admin_session
from app.resource_types import ResourceType
from src.repositories import resource_grants_repo


def curated_domain_ids(user: dict) -> set[str] | None:
    if is_admin_session(user):
        return None
    return set(
        resource_grants_repo().list_resource_ids_for_user(
            user["id"], ResourceType.MEMORY_DOMAIN_CURATION.value, include_everyone=False
        )
    )
