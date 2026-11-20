from __future__ import annotations

import logging
from typing import Any

from src.repositories import memory_domains_repo, metric_owners_repo, metric_repo, resource_grants_repo

logger = logging.getLogger(__name__)


def _metrics(owner_ids: set[str], caller: dict[str, Any]) -> list[dict[str, Any]]:
    from app.api.metrics import _first_inaccessible_table
    from src.rbac import get_accessible_tables

    owned = [r["metric_id"] for r in metric_owners_repo().list_all() if r.get("owner_user_id") in owner_ids]
    if not owned:
        return []
    accessible = get_accessible_tables(caller)
    allowed = None if accessible is None else set(accessible)
    repo = metric_repo()
    items: list[dict[str, Any]] = []
    for metric_id in sorted(owned):
        metric = repo.get(metric_id)
        if metric is None:
            continue
        if _first_inaccessible_table(metric, allowed) is not None:
            continue
        items.append(
            {
                "kind": "metric",
                "id": metric_id,
                "name": metric.get("display_name") or metric.get("name") or metric_id,
                "href": f"/metric-catalog/{metric_id}",
            }
        )
    return items


def _domains(kind: str, domain_ids: set[str] | frozenset[str], caller: dict[str, Any]) -> list[dict[str, Any]]:
    from src.company_decisions.rights import reaches
    from src.corporate_memory.delivery import audience_for

    if not domain_ids:
        return []
    audience = audience_for(caller)
    repo = memory_domains_repo()
    items: list[dict[str, Any]] = []
    for domain_id in sorted(domain_ids):
        domain = repo.get(domain_id)
        if domain is None or not reaches(audience, domain_id):
            continue
        slug = domain.get("slug")
        items.append(
            {
                "kind": kind,
                "id": domain_id,
                "name": domain.get("name") or slug or domain_id,
                "href": f"/memory/d/{slug}" if slug else None,
            }
        )
    return items


def also_owns(owner_id: str, caller: dict[str, Any]) -> list[dict[str, Any]]:
    from app.resource_types import ResourceType
    from src.corporate_memory.who_decides import curated_domains_by_person

    items: list[dict[str, Any]] = []
    try:
        items.extend(_metrics({owner_id}, caller))
    except Exception:
        logger.exception("people: reading the metrics %s owns failed", owner_id)
    try:
        decided = set(
            resource_grants_repo().list_resource_ids_for_user(
                owner_id, ResourceType.DECISION_DOMAIN.value, include_everyone=False
            )
        )
        items.extend(_domains("decision_domain", decided, caller))
    except Exception:
        logger.exception("people: reading the decision domains of %s failed", owner_id)
    try:
        items.extend(_domains("curated_domain", curated_domains_by_person().get(owner_id, frozenset()), caller))
    except Exception:
        logger.exception("people: reading the curated domains of %s failed", owner_id)
    return items
