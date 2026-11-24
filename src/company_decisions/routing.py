from __future__ import annotations

from dataclasses import dataclass

from app.resource_types import ResourceType

SOURCE_DECISION_DOMAIN = "decision_domain"
SOURCE_ADMINS = "admins"


@dataclass(frozen=True)
class RoutingResult:
    user_ids: list[str]
    source: str
    unowned: bool


def _admin_ids() -> list[str]:
    from app.notifications import admin_recipients

    return sorted({r["id"] for r in admin_recipients()})


def owners_by_domain() -> dict[str, list[str]]:
    from src.repositories import resource_grants_repo, user_group_members_repo
    from src.service_accounts import is_person

    owners: dict[str, set[str]] = {}
    members = user_group_members_repo()
    for grant in resource_grants_repo().list_all(resource_type=ResourceType.DECISION_DOMAIN.value):
        for member in members.list_members_for_group(grant["group_id"]):
            if member.get("active", True) is not False and is_person(member):
                owners.setdefault(str(grant["resource_id"]), set()).add(str(member["id"]))
    return {domain_id: sorted(user_ids) for domain_id, user_ids in owners.items()}


def _domain_owner_ids(domain_id: str) -> list[str]:
    return owners_by_domain().get(domain_id, [])


def owners_for(domain_id: str | None) -> RoutingResult:
    if domain_id is not None:
        owners = _domain_owner_ids(domain_id)
        if owners:
            return RoutingResult(user_ids=owners, source=SOURCE_DECISION_DOMAIN, unowned=False)
    return RoutingResult(user_ids=_admin_ids(), source=SOURCE_ADMINS, unowned=True)
