from __future__ import annotations

from typing import Any


def deep_merge(base: dict, patch: dict) -> dict:
    out = dict(base)
    for key, value in patch.items():
        if value is None:
            out.pop(key, None)
        elif isinstance(value, dict):
            current = out.get(key)
            merged = deep_merge(current if isinstance(current, dict) else {}, value)
            if merged or not value:
                out[key] = merged
            else:
                out.pop(key, None)
        else:
            out[key] = value
    return out


def merge_overlay_sections(overlay: dict[str, Any], sections: dict[str, dict[str, Any]]) -> dict[str, Any]:
    out = dict(overlay)
    for section, patch in sections.items():
        existing = out.get(section)
        merged = deep_merge(existing if isinstance(existing, dict) else {}, patch)
        if merged or not patch:
            out[section] = merged
        else:
            out.pop(section, None)
    return out
