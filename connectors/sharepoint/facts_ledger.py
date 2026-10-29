from __future__ import annotations

from typing import Any

_UNCHECKED = object()


def is_up_to_date(
    entry: dict[str, Any] | None, *, sha256: str, model: str, fingerprint: str, document_date: Any = _UNCHECKED
) -> bool:
    """True when this document has already been extracted under exactly the
    same content, model and effective prompt.

    All three, not just the content hash: a prompt edit or a model change
    is precisely when an operator expects a re-extraction, and a state file
    keyed on content alone would silently refuse to give them one.
    """
    if not isinstance(entry, dict) or entry.get("status") != "done":
        return False
    if document_date is not _UNCHECKED and "document_date" in entry and entry["document_date"] != document_date:
        return False
    return (
        entry.get("extracted_sha") == sha256
        and entry.get("model") == model
        and entry.get("prompt_fingerprint") == fingerprint
    )
