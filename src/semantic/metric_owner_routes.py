from __future__ import annotations

from collections.abc import Mapping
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
    from src.service_accounts import is_person

    users = users_repo()
    owners: dict[str, str] = {}
    people: dict[str, bool] = {}
    for row in metric_owners_repo().list_all():
        user_id = row["owner_user_id"]
        if user_id not in people:
            user = users.get_by_id(user_id)
            people[user_id] = bool(user) and user.get("active", True) is not False and is_person(user)
        if people[user_id]:
            owners[row["metric_id"]] = user_id
    return owners


def owned_metric_ids(user_id: str | None) -> frozenset[str]:
    if not user_id:
        return frozenset()
    return frozenset(metric_id for metric_id, owner in live_owners().items() if owner == user_id)


def finding_scope(payload: Mapping[str, Any]) -> str:
    return str(payload.get("scope") or ORG_SCOPE)


def finding_metric_id(payload: Mapping[str, Any]) -> str | None:
    value = payload.get("metric_id")
    return str(value) if value else None


def owner_may_see(owned: frozenset[str], proposal: Mapping[str, Any]) -> bool:
    from src.semantic.annotation_review import TARGET_KIND

    if proposal.get("target_kind") != TARGET_KIND:
        return False
    payload = proposal.get("payload") or {}
    metric_id = finding_metric_id(payload)
    return (
        metric_id is not None
        and metric_id in owned
        and finding_scope(payload) == ORG_SCOPE
        and payload.get("admin_only") is not True
    )


def metric_id_for_address(model_row: Mapping[str, Any], address: Any) -> str | None:
    from app.web.semantic_layer_view import projected_metric_ids

    names = [name for kind, name in getattr(address, "segments", ()) if kind == "metric"]
    if len(names) != 1:
        return None
    matches = [metric_id for metric_id, name in projected_metric_ids(dict(model_row)).items() if name == names[0]]
    return matches[0] if len(matches) == 1 else None
