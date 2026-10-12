from __future__ import annotations

from typing import Any

_EDITABLE = ("title", "statement", "entities", "audience", "domain_ids")


def merged_payload(payload: dict[str, Any], edits: dict[str, Any] | None) -> dict[str, Any]:
    merged = dict(payload)
    for key in _EDITABLE:
        if edits and edits.get(key) is not None:
            merged[key] = edits[key]
    merged["statement"] = str(merged.get("statement") or "").strip()
    merged["title"] = " ".join(str(merged.get("title") or "").split())
    merged["entities"] = [str(e) for e in merged.get("entities") or []]
    merged["domain_ids"] = list(dict.fromkeys(str(d) for d in merged.get("domain_ids") or []))
    merged["audience"] = str(merged.get("audience") or "all")
    merged["conflict_item_ids"] = [str(i) for i in merged.get("conflict_item_ids") or []]
    return merged
