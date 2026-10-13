from __future__ import annotations

from collections.abc import Collection, Mapping

MAX_DEPTH = 256


def nearest_acl_root(
    item_id: str, parents: Mapping[str, str | None], roots: Collection[str], *, include_self: bool = True
) -> str | None:
    current: str | None = item_id if include_self else parents.get(item_id)
    if not include_self and item_id not in parents:
        return None
    for _ in range(MAX_DEPTH):
        if current is None:
            return None
        if current in roots:
            return current
        if current not in parents:
            return None
        current = parents[current]
    return None
