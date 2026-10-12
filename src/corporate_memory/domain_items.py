from __future__ import annotations

from collections.abc import Mapping

from src.corporate_memory.delivery import DeliveryAudience, admits, delivery_enabled, sharepoint_readable


def active_items() -> list[dict]:
    if not delivery_enabled():
        return []
    from src.repositories import memory_items_repo

    return memory_items_repo().list_active_for_delivery()


def _in_domain(item: Mapping, domain_id: str) -> bool:
    return domain_id in {str(d) for d in item.get("domain_ids") or []}


def items_in_domain(domain_id: str, audience: DeliveryAudience | None = None) -> list[dict]:
    items = [
        item
        for item in active_items()
        if _in_domain(item, domain_id) and (audience is None or admits(audience, item, domain_id=domain_id))
    ]
    return items if audience is None else sharepoint_readable(audience, items)


def counts_by_domain(audience: DeliveryAudience | None = None) -> dict[str, int]:
    counts: dict[str, int] = {}
    items = active_items() if audience is None else sharepoint_readable(audience, active_items())
    for item in items:
        for raw in item.get("domain_ids") or []:
            domain_id = str(raw)
            if audience is None or admits(audience, item, domain_id=domain_id):
                counts[domain_id] = counts.get(domain_id, 0) + 1
    return counts
