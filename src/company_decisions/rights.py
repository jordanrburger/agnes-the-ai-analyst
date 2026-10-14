from __future__ import annotations

from typing import Any

from app.auth.access import is_admin_session, is_user_admin
from app.auth.session_principal import PRINCIPAL_TYPES
from app.resource_types import ResourceType
from src.corporate_memory.delivery import DeliveryAudience
from src.repositories import resource_grants_repo


def person_id(user: Any) -> str | None:
    if isinstance(user, PRINCIPAL_TYPES) or not isinstance(user, dict):
        return None
    return user.get("id")


def owned_domain_ids(user: Any) -> set[str] | None:
    pid = person_id(user)
    if pid is None:
        return set()
    if is_admin_session(user):
        return None
    return set(
        resource_grants_repo().list_resource_ids_for_user(
            pid, ResourceType.DECISION_DOMAIN.value, include_everyone=False
        )
    )


def owns(owned: set[str] | None, domain_id: str | None) -> bool:
    if owned is None:
        return True
    return domain_id is not None and domain_id in owned


def user_holds_rights(user_id: str, domain_id: str | None) -> bool:
    if is_user_admin(user_id):
        return True
    if domain_id is None:
        return False
    granted = resource_grants_repo().list_resource_ids_for_user(
        user_id, ResourceType.DECISION_DOMAIN.value, include_everyone=False
    )
    return domain_id in granted


def reaches(audience: DeliveryAudience, domain_id: str | None) -> bool:
    if domain_id is None:
        return not audience.restricted
    return audience.domain_ids is None or domain_id in audience.domain_ids
