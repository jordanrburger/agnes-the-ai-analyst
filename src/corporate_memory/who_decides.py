from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Literal

from app.resource_types import ResourceType
from src.repositories import resource_grants_repo, user_group_members_repo
from src.repositories.improvement_proposals_pg import OPEN_STATUSES, TARGET_KIND_MEMORY
from src.service_accounts import is_person

WhoDecidesKind = Literal["admins", "domain_curators", "no_shared_curator"]


def _curated_domains_by_group() -> dict[str, set[str]]:
    by_group: dict[str, set[str]] = {}
    for grant in resource_grants_repo().list_all(resource_type=ResourceType.MEMORY_DOMAIN_CURATION.value):
        by_group.setdefault(str(grant["group_id"]), set()).add(str(grant["resource_id"]))
    return by_group


def curated_domains_by_person() -> dict[str, frozenset[str]]:
    members_repo = user_group_members_repo()
    by_person: dict[str, set[str]] = {}
    for group_id, domain_ids in _curated_domains_by_group().items():
        for member in members_repo.list_members_for_group(group_id):
            if member.get("active") is not False and is_person(member):
                by_person.setdefault(str(member["id"]), set()).update(domain_ids)
    return {user_id: frozenset(domains) for user_id, domains in by_person.items()}


def curators_of(domain_id: str) -> list[str]:
    return sorted(user_id for user_id, domains in curated_domains_by_person().items() if domain_id in domains)


def curators_domain_sets() -> list[frozenset[str]]:
    return list(curated_domains_by_person().values())


def _named_domains(row: Mapping[str, Any]) -> list[str]:
    return [str(d) for d in (row.get("payload") or {}).get("domain_ids") or []]


def _curators_may_decide(row: Mapping[str, Any]) -> bool:
    payload = row.get("payload") or {}
    return row.get("target_kind") == TARGET_KIND_MEMORY and payload.get("admin_only") is not True


def needs_curator_sets(rows: Iterable[Mapping[str, Any]]) -> bool:
    return any(row.get("status") in OPEN_STATUSES and _curators_may_decide(row) and _named_domains(row) for row in rows)


def who_decides(row: Mapping[str, Any], curator_sets: Sequence[frozenset[str]]) -> dict[str, Any] | None:
    if row.get("target_kind") != TARGET_KIND_MEMORY or row.get("status") not in OPEN_STATUSES:
        return None
    domain_ids = _named_domains(row)
    if not _curators_may_decide(row) or not domain_ids:
        return {"kind": "admins", "domain_ids": []}
    named = set(domain_ids)
    shared = any(named <= curated for curated in curator_sets)
    return {"kind": "domain_curators" if shared else "no_shared_curator", "domain_ids": domain_ids}
