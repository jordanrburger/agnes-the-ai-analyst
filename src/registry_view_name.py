from __future__ import annotations

from collections.abc import Mapping
from typing import Any

SERVED_UNDER_REGISTRY_ID = frozenset({"collection"})


def view_name_for_registry_row(row: Mapping[str, Any]) -> str:
    if (row.get("source_type") or "") in SERVED_UNDER_REGISTRY_ID and row.get("id"):
        return str(row["id"])
    return str(row.get("name") or row.get("id") or "")
