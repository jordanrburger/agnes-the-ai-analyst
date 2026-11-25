from __future__ import annotations

from typing import Any

_UNCHECKED = object()


def is_current_version(entry: dict[str, Any], *, model: str, fingerprint: str) -> bool:
    return entry.get("model") == model and entry.get("prompt_fingerprint") == fingerprint


def is_up_to_date(
    entry: dict[str, Any] | None,
    *,
    sha256: str,
    model: str,
    fingerprint: str,
    document_date: Any = _UNCHECKED,
    compare_version: bool = False,
) -> bool:
    if isinstance(entry, dict) and entry.get("status") == "empty_reply":
        return entry.get("extracted_sha") == sha256 and is_current_version(entry, model=model, fingerprint=fingerprint)
    if not isinstance(entry, dict) or entry.get("status") != "done":
        return False
    if document_date is not _UNCHECKED and "document_date" in entry and entry["document_date"] != document_date:
        return False
    if entry.get("extracted_sha") != sha256:
        return False
    return not compare_version or is_current_version(entry, model=model, fingerprint=fingerprint)
