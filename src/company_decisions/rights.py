from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.auth.access import is_admin_session
from app.auth.dependencies import is_person_token_payload
from app.auth.elevation import admin_reach
from app.auth.session_principal import PRINCIPAL_TYPES
from app.resource_types import ResourceType
from src.corporate_memory.delivery import DeliveryAudience, audience_for
from src.repositories import memory_domains_repo, resource_grants_repo
from src.repositories.company_decisions_pg import ACTIVE, PENDING, REJECTED
from src.service_accounts import is_person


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
    if admin_reach(user_id, rolling_out=True):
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


def domain_live(domain_id: str | None) -> bool:
    return domain_id is None or memory_domains_repo().get(domain_id) is not None


def holds_person_credential(user: Any, token_payload: dict | None) -> bool:
    return not isinstance(user, PRINCIPAL_TYPES) and is_person(user) and is_person_token_payload(token_payload)


@dataclass(frozen=True)
class Visibility:
    owned: set[str] | None
    party_user_id: str | None
    audience: DeliveryAudience


def visibility(user: Any, *, person_credential: bool) -> Visibility:
    if not person_credential:
        return Visibility(owned=set(), party_user_id=None, audience=audience_for(user))
    return Visibility(owned=owned_domain_ids(user), party_user_id=person_id(user), audience=audience_for(user))


def can_see(view: Visibility, row: dict[str, Any]) -> bool:
    if owns(view.owned, row["domain_id"]):
        return True
    if row["status"] in (PENDING, REJECTED):
        return view.party_user_id is not None and view.party_user_id in (row["recorded_by"], row["decided_by_user_id"])
    return row["status"] == ACTIVE and reaches(view.audience, row["domain_id"]) and domain_live(row["domain_id"])
