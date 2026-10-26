from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

SERVED_UNDER_REGISTRY_ID = frozenset({"collection"})
_UPLOAD_DESCRIPTION = re.compile(r"^Uploaded file (\S+) in collection ")


def clean_collection_name(name: str) -> str:
    return " ".join("".join(ch if ch.isprintable() else " " for ch in name).split())


def upload_description(base: str, collection_name: str) -> str:
    return f"Uploaded file {base} in collection {clean_collection_name(collection_name)}"


def renamed_upload_description(description: str, old_names: tuple[str, ...], new_name: str) -> str | None:
    match = _UPLOAD_DESCRIPTION.match(description)
    if not match or description[match.end() :] not in {clean_collection_name(n) for n in old_names}:
        return None
    return upload_description(match.group(1), new_name)


def view_name_for_registry_row(row: Mapping[str, Any]) -> str:
    if (row.get("source_type") or "") in SERVED_UNDER_REGISTRY_ID and row.get("id"):
        return str(row["id"])
    return str(row.get("name") or row.get("id") or "")


def display_name_for_registry_row(row: Mapping[str, Any]) -> str:
    name = str(row.get("name") or row.get("id") or "")
    if (row.get("source_type") or "") not in SERVED_UNDER_REGISTRY_ID or not row.get("id"):
        return name
    if name != str(row["id"]):
        return name
    match = _UPLOAD_DESCRIPTION.match(str(row.get("description") or ""))
    return match.group(1) if match else str(row["id"])
