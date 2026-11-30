from __future__ import annotations

from collections.abc import Iterable, Mapping
from functools import partial
from typing import Any

ORG_SCOPE = "all"


def governance_on() -> bool:
    from app.instance_config import get_metric_governance_enabled
    from src.repositories import use_pg

    return use_pg() and get_metric_governance_enabled()


def live_owners() -> dict[str, str]:
    if not governance_on():
        return {}
    from src.repositories import metric_owners_repo, users_repo
    from src.request_memo import memoized_read
    from src.service_accounts import is_person

    users = users_repo()
    owners: dict[str, str] = {}
    people: dict[str, bool] = {}
    owners_repo = metric_owners_repo()
    for row in memoized_read(("metric_owners_all",), owners_repo.list_all, on=owners_repo):
        user_id = row["owner_user_id"]
        if user_id not in people:
            user = memoized_read(("user_row", user_id), partial(users.get_by_id, user_id), tables=("users",), on=users)
            people[user_id] = bool(user) and user.get("active", True) is not False and is_person(user)
        if people[user_id]:
            owners[row["metric_id"]] = user_id
    return owners


def owned_metric_ids(user_id: str | None) -> frozenset[str]:
    if not user_id:
        return frozenset()
    return frozenset(metric_id for metric_id, owner in live_owners().items() if owner == user_id)


def readable_memory_domain_ids(user_id: str | None) -> frozenset[str]:
    if not user_id:
        return frozenset()
    from app.resource_types import ResourceType
    from src.repositories import memory_domains_repo, resource_grants_repo

    granted = frozenset(resource_grants_repo().list_resource_ids_for_user(user_id, ResourceType.MEMORY_DOMAIN.value))
    if not granted:
        return granted
    domains = memory_domains_repo()
    return frozenset(domain_id for domain_id in granted if domains.get(domain_id) is not None)


def owner_readable_domains() -> dict[str, frozenset[str]]:
    by_user: dict[str, frozenset[str]] = {}
    reach: dict[str, frozenset[str]] = {}
    for metric_id, user_id in live_owners().items():
        if user_id not in by_user:
            by_user[user_id] = readable_memory_domain_ids(user_id)
        reach[metric_id] = by_user[user_id]
    return reach


def finding_scope(payload: Mapping[str, Any]) -> str:
    return str(payload.get("scope") or ORG_SCOPE)


def finding_metric_id(payload: Mapping[str, Any]) -> str | None:
    value = payload.get("metric_id")
    return str(value) if value else None


def owner_may_see(
    owned: frozenset[str],
    proposal: Mapping[str, Any],
    models: dict[str, Any] | None = None,
    readable_domains: frozenset[str] = frozenset(),
) -> bool:
    from src.corporate_memory.source_gaps import GAP_FIX, SOURCE_GAP, gap_kind
    from src.semantic.annotation_review import TARGET_KIND

    if not owned or proposal.get("target_kind") not in (TARGET_KIND, SOURCE_GAP):
        return False
    payload = proposal.get("payload") or {}
    if finding_scope(payload) != ORG_SCOPE or payload.get("admin_only") is True:
        return False
    if proposal.get("target_kind") == SOURCE_GAP:
        return (
            gap_kind(payload) == GAP_FIX
            and finding_metric_id(payload) in owned
            and set(payload.get("domain_ids") or []) <= readable_domains
        )
    return metric_id_for_finding(payload, models) in owned


def metric_id_for_entities(entities: Iterable[Any]) -> str | None:
    from src.corporate_memory.source_gaps import normalise_name
    from src.repositories import metric_repo

    wanted = {normalise_name(entity) for entity in entities} - {""}
    if not wanted:
        return None
    matches = {
        str(row["id"])
        for row in metric_repo().list()
        if wanted & {normalise_name(row.get(key)) for key in ("id", "name", "display_name")}
    }
    return matches.pop() if len(matches) == 1 else None


def metric_id_for_finding(payload: Mapping[str, Any], models: dict[str, Any] | None = None) -> str | None:
    from src.repositories import semantic_model_repo
    from src.semantic.addresses import AddressError, parse_address

    try:
        address = parse_address(str(payload.get("address") or ""))
    except AddressError:
        return None
    model_id = str(payload.get("model_id") or "")
    if models is None:
        row = semantic_model_repo().get(model_id)
    else:
        if model_id not in models:
            models[model_id] = semantic_model_repo().get(model_id)
        row = models[model_id]
    return metric_id_for_address(row, address) if row is not None else None


def metric_id_for_address(model_row: Mapping[str, Any], address: Any) -> str | None:
    from src.semantic.addresses import AddressError, select_model
    from src.semantic.projection import projected_metric_id

    names = [name for kind, name in getattr(address, "segments", ()) if kind == "metric"]
    document = model_row.get("document_json")
    if len(names) != 1 or not isinstance(document, dict):
        return None
    try:
        model = select_model(document, address.model_slug)
    except AddressError:
        return None
    if not any(isinstance(m, dict) and m.get("name") == names[0] for m in model.get("metrics") or []):
        return None
    return projected_metric_id(str(model_row.get("source") or ""), model_row.get("source_ref"), model, names[0])
