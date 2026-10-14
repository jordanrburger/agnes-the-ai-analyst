from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass

from connectors.sharepoint.access.ancestry import nearest_acl_root
from connectors.sharepoint.access.enumerate import DriveInventory
from src.sharepoint_access.store_types import FileBinding


@dataclass(frozen=True)
class BindPlan:
    parent_root: dict[str, str | None]
    bindings: tuple[FileBinding, ...]
    unresolved_items: tuple[str, ...]


def plan_bindings(inventory: DriveInventory, acl_roots: Collection[str], ingested: Mapping[str, list[str]]) -> BindPlan:
    roots = set(acl_roots)
    parent_root = {root: nearest_acl_root(root, inventory.parents, roots, include_self=False) for root in sorted(roots)}
    bindings: list[FileBinding] = []
    unresolved: list[str] = []
    for item_id in sorted(inventory.files_seen):
        root = nearest_acl_root(item_id, inventory.parents, roots)
        if root is None:
            unresolved.append(item_id)
            continue
        bindings.extend(
            FileBinding(file_id, item_id, root, inventory.parents.get(item_id)) for file_id in ingested.get(item_id, ())
        )
    return BindPlan(parent_root=parent_root, bindings=tuple(bindings), unresolved_items=tuple(unresolved))
