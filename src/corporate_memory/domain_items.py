from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from src.corporate_memory.delivery import DeliveryAudience, admits, delivery_enabled, sharepoint_readable
from src.corporate_memory.scope import MemoryReader


def active_items(reader: MemoryReader) -> list[dict]:
    if not delivery_enabled():
        return []
    from src.repositories import memory_items_repo

    return memory_items_repo().list_active_for_delivery(reader=reader)


def _reader(audience: DeliveryAudience | None) -> MemoryReader:
    return MemoryReader.organisation() if audience is None else audience.reader


def _in_domain(item: Mapping, domain_id: str) -> bool:
    return domain_id in {str(d) for d in item.get("domain_ids") or []}


def _scope_readable(scope: Any, items: list[dict]) -> list[dict]:
    from src.sharepoint_access.manifest import readable_memory_items

    return items if scope is None else readable_memory_items(scope, items)


def items_in_domain(domain_id: str, audience: DeliveryAudience | None = None, scope: Any = None) -> list[dict]:
    items = [
        item
        for item in active_items(_reader(audience))
        if _in_domain(item, domain_id) and (audience is None or admits(audience, item, domain_id=domain_id))
    ]
    items = _scope_readable(scope, items)
    return items if audience is None else sharepoint_readable(audience, items)


def counts_by_domain(audience: DeliveryAudience | None = None, scope: Any = None) -> dict[str, int]:
    counts: dict[str, int] = {}
    items = _scope_readable(scope, active_items(_reader(audience)))
    if audience is not None:
        items = sharepoint_readable(audience, items)
    for item in items:
        for raw in item.get("domain_ids") or []:
            domain_id = str(raw)
            if audience is None or admits(audience, item, domain_id=domain_id):
                counts[domain_id] = counts.get(domain_id, 0) + 1
    return counts
