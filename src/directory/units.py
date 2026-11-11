from __future__ import annotations

import json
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
