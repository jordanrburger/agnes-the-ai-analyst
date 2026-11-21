from __future__ import annotations

import json
from typing import Any

AGNES_VENDOR = "agnes"
POWERBI_KEY = "powerbi"
CONVERTER_VENDOR = "power_bi"
CONVERTER_KEYS = {"isHidden": bool, "formatString": str}


def powerbi_payload(obj: Any) -> dict[str, Any]:
    if not isinstance(obj, dict):
        return {}
    merged: dict[str, Any] = {}
    for ext in obj.get("custom_extensions") or []:
        if not isinstance(ext, dict):
            continue
        vendor = str(ext.get("vendor_name") or "").casefold()
        if vendor not in (AGNES_VENDOR, CONVERTER_VENDOR):
            continue
        raw = ext.get("data")
        try:
            data = raw if isinstance(raw, dict) else json.loads(raw or "")
        except (TypeError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        if vendor == CONVERTER_VENDOR:
            merged.update({k: v for k, v in data.items() if k in CONVERTER_KEYS and isinstance(v, CONVERTER_KEYS[k])})
        elif isinstance(data.get(POWERBI_KEY), dict):
            merged.update(data[POWERBI_KEY])
    return merged


def is_hidden(obj: Any) -> bool:
    return powerbi_payload(obj).get("isHidden") is True


def not_joinable(document: dict[str, Any], dataset_name: Any) -> list[str]:
    left_out = powerbi_payload(document).get("relationships_not_modelled") or []
    notes: list[str] = []
    for rel in left_out:
        if not isinstance(rel, dict) or dataset_name not in (rel.get("fromTable"), rel.get("toTable")):
            continue
        notes.append(
            f"{str(rel.get('reason', 'unusable')).replace('_', ' ')} relationship "
            f"{rel.get('fromTable')}.{rel.get('fromColumn')} -> {rel.get('toTable')}.{rel.get('toColumn')}: "
            "do not join on it"
        )
    return notes


def import_notes(document: dict[str, Any]) -> list[str]:
    payload = powerbi_payload(document)
    notes: list[str] = []
    for measure in payload.get("measures_skipped") or []:
        if isinstance(measure, dict):
            notes.append(
                f"Measure {measure.get('name')!r} on {measure.get('dataset')!r} has no expression and was not imported."
            )
    for rel in payload.get("relationships_not_modelled") or []:
        if isinstance(rel, dict):
            reason = str(rel.get("reason", "unusable")).replace("_", " ")
            notes.append(
                f"Relationship {rel.get('fromTable')}.{rel.get('fromColumn')} to {rel.get('toTable')}.{rel.get('toColumn')} "
                f"is {reason} and is not offered as a join."
            )
    return notes


def _annotated_field(field: Any) -> Any:
    payload = powerbi_payload(field)
    if not payload or not isinstance(field, dict):
        return field
    extra = {}
    if payload.get("formatString"):
        extra["format"] = payload["formatString"]
    if payload.get("isHidden"):
        extra["hidden"] = True
    return {**field, **extra}


def annotate_full(obj: dict[str, Any], semantic_type: str | None, document: dict[str, Any]) -> dict[str, Any]:
    payload = powerbi_payload(obj)
    out = dict(obj)
    if semantic_type == "metric":
        if payload.get("formatString"):
            out["format"] = payload["formatString"]
        if payload.get("isHidden"):
            out["hidden"] = True
    elif semantic_type == "dataset":
        if payload.get("isHidden"):
            out["hidden"] = True
        if isinstance(out.get("fields"), list):
            out["fields"] = [_annotated_field(f) for f in out["fields"]]
        notes = not_joinable(document, out.get("name"))
        if notes:
            out["not_joinable"] = notes
    return out
