from __future__ import annotations

from typing import Any

_EDITABLE = ("title", "statement", "entities", "scope", "domain_ids")


def merged_payload(payload: dict[str, Any], edits: dict[str, Any] | None) -> dict[str, Any]:
    merged = dict(payload)
    if edits and edits.get("scope") is None and edits.get("audience") is not None:
        edits = {**edits, "scope": edits["audience"]}
    for key in _EDITABLE:
        if edits and edits.get(key) is not None:
            merged[key] = edits[key]
    merged["statement"] = str(merged.get("statement") or "").strip()
    merged["title"] = " ".join(str(merged.get("title") or "").split())
    merged["entities"] = [str(e) for e in merged.get("entities") or []]
    merged["domain_ids"] = list(dict.fromkeys(str(d) for d in merged.get("domain_ids") or []))
    merged["scope"] = str(merged.get("scope") or merged.pop("audience", None) or "all")
    merged.pop("audience", None)
    merged["conflict_item_ids"] = [str(i) for i in merged.get("conflict_item_ids") or []]
    return merged


def _comparable(key: str, value: Any) -> Any:
    if key in ("statement", "title"):
        return " ".join(str(value or "").split())
    if key in ("entities", "domain_ids"):
        return [str(v) for v in value or []]
    return str(value or "all")


def edited_fields(original: dict[str, Any], merged: dict[str, Any]) -> list[str]:
    return sorted(key for key in _EDITABLE if _comparable(key, original.get(key)) != _comparable(key, merged.get(key)))
