from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from app.auth.access import is_admin_session
from app.resource_types import ResourceType
from src.corporate_memory.delivery import delivery_enabled
from src.repositories import resource_grants_repo
from src.repositories.improvement_proposals_pg import TARGET_KIND_MEMORY
from src.request_memo import memoized_read


def curated_domain_ids(user: dict) -> set[str] | None:
    if is_admin_session(user):
        return None
    return explicit_curated_domain_ids(user)


def explicit_curated_domain_ids(user: dict) -> set[str]:
    return set(
        memoized_read(
            ("curated_domain_ids", user["id"]),
            lambda: resource_grants_repo().list_resource_ids_for_user(
                user["id"], ResourceType.MEMORY_DOMAIN_CURATION.value, include_everyone=False
            ),
        )
    )


def metric_owner_scope(user: dict) -> frozenset[str]:
    if is_admin_session(user):
        return frozenset()
    from src.semantic.metric_owner_routes import owned_metric_ids

    return owned_metric_ids(user.get("id"))


def metric_owner_domains(user: dict, owned: frozenset[str]) -> frozenset[str]:
    if not owned:
        return frozenset()
    from src.semantic.metric_owner_routes import readable_memory_domain_ids

    return readable_memory_domain_ids(user.get("id"))


def memory_reviewer_visible(user: dict) -> bool:
    curated = curated_domain_ids(user)
    return curated is None or bool(curated)


def sees_domains(curated: set[str] | None, domain_ids: Sequence[str]) -> bool:
    return curated is None or bool(set(domain_ids) & curated)


def sees_proposal(curated: set[str] | None, proposal: dict[str, Any]) -> bool:
    if curated is None:
        return True
    payload = proposal.get("payload") or {}
    if proposal.get("target_kind") != TARGET_KIND_MEMORY or payload.get("admin_only") is True:
        return False
    return sees_domains(curated, payload.get("domain_ids") or [])


def memory_review_reachable(user: dict) -> bool:
    return delivery_enabled() and memory_reviewer_visible(user)


def approval_item_ids(proposal: Mapping[str, Any]) -> list[str]:
    target = proposal.get("target_id")
    if not target:
        return []
    action = proposal.get("action")
    if action in ("update", "retire"):
        return [str(target)]
    if action == "resolve_conflict":
        named = (proposal.get("payload") or {}).get("conflict_item_ids") or []
        return list(dict.fromkeys([str(target), *(str(i) for i in named if i)]))
    return []


def may_approve(
    curated: set[str] | None, proposal: Mapping[str, Any], item_domains: Mapping[str, Sequence[str]]
) -> bool:
    if curated is None:
        return True
    payload = proposal.get("payload") or {}
    named = set(payload.get("domain_ids") or [])
    if payload.get("admin_only") is True or not named or not named <= curated:
        return False
    for item_id in approval_item_ids(proposal):
        domains = set(item_domains.get(item_id) or [])
        if not domains or not domains <= curated:
            return False
    return True
