from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any


def unit_path_of(unit: Any, unit_path: Any) -> list[str] | None:
    path = json.loads(unit_path) if isinstance(unit_path, str) else unit_path
    if isinstance(path, list):
        parts = [str(part) for part in path if part]
        if parts:
            return parts
    if isinstance(unit, str) and unit.strip():
        return [unit]
    return None


def attributes_unit_path(attrs: dict[str, Any] | None) -> list[str] | None:
    if not attrs:
        return None
    return unit_path_of(attrs.get("unit"), attrs.get("unit_path"))


Branches = dict[str, set[tuple[str, ...]]]


def unit_branches(paths: Iterable[list[str] | None]) -> Branches:
    found: Branches = {}
    for path in paths:
        if path:
            for depth in range(1, len(path) + 1):
                found.setdefault(path[depth - 1], set()).add(tuple(path[:depth]))
    return found


def placed_unit(attrs: dict[str, Any] | None, branches: Branches) -> tuple[list[str] | None, list[tuple[str, ...]]]:
    path = attributes_unit_path(attrs)
    if not path or (attrs or {}).get("unit_path"):
        return path, []
    found = sorted(branches.get(path[0]) or ())
    if not found:
        return path, []
    if len(found) == 1:
        return list(found[0]), []
    common: list[str] = []
    for parts in zip(*found, strict=False):
        if len(set(parts)) > 1:
            break
        common.append(parts[0])
    return common or None, found


def placed_units(
    attributes: dict[str, dict[str, Any]], keys: Iterable[str] | None = None
) -> dict[str, list[str] | None]:
    from src.repositories import directory_repo

    wanted = list(attributes) if keys is None else list(keys)
    if not any(
        (attributes.get(k) or {}).get("unit") and not (attributes.get(k) or {}).get("unit_path") for k in wanted
    ):
        return {k: attributes_unit_path(attributes.get(k)) for k in wanted}
    branches = unit_branches(directory_repo().branch_paths())
    return {k: placed_unit(attributes.get(k), branches)[0] for k in wanted}
