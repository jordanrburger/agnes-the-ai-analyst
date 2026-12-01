from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

SERVED_UNDER_REGISTRY_ID = frozenset({"collection"})
_UPLOAD_PREFIX = "Uploaded file "
_COLLECTION_SEPARATOR = " in collection "
_UPLOAD_DESCRIPTION = re.compile(r"^Uploaded file (\S+) in collection ")


def collection_label(name: str, corpus_id: str) -> str:
    return " ".join("".join(ch if ch.isprintable() else " " for ch in name).split()) or corpus_id


def upload_description(base: str, label: str) -> str:
    return f"{_UPLOAD_PREFIX}{base}{_COLLECTION_SEPARATOR}{label}"


def renamed_upload_description(description: str, old_labels: tuple[str, ...], label: str) -> str | None:
    if not description.startswith(_UPLOAD_PREFIX):
        return None
    base, separator, old_label = description[len(_UPLOAD_PREFIX) :].partition(_COLLECTION_SEPARATOR)
    if not separator or not base.strip() or old_label not in old_labels:
        return None
    renamed = upload_description(base, label)
    return None if renamed == description else renamed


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
