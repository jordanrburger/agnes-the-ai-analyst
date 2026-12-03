from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from app.api.agents_admin import AGENT_NAME_MAX, UpdateAgentRequest, _validated_agent_name

TONES = ("concise", "friendly", "formal", "playful")

_PATCH_MAX_LENGTHS = {
    "name": AGENT_NAME_MAX,
    "role": 200,
    "tone": 40,
    "greeting": 500,
    "instructions": 20000,
}

SURFACES = ("web", "slack", "telegram", "cli", "mcp")

PATCHABLE = ("name", "role", "instructions", "tone", "greeting", "knowledge", "plugins", "surfaces")


def sanitize_agent_patch(
    raw: Any,
    *,
    knowledge_ids: set,
    plugin_ids: set,
    current_surfaces: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Reduce a model-proposed patch to what it is allowed to change.

    Silent dropping is deliberate: a hallucinated id or an invented tone is a
    model error, not an owner error, and failing the whole turn over it would
    lose the good half of the patch. What survived is echoed back to the page
    in the response, so the owner sees exactly what changed.
    """
    if not isinstance(raw, dict):
        return {}
    patch: dict[str, Any] = {}
    for key in PATCHABLE:
        if key not in raw:
            continue
        value = raw[key]
        if key in ("name", "role", "instructions", "greeting"):
            if isinstance(value, str) and value.strip():
                patch[key] = value.strip()
        elif key == "tone":
            if value in TONES:
                patch[key] = value
        elif key == "knowledge":
            if isinstance(value, list):
                patch[key] = [v for v in value if isinstance(v, str) and v in knowledge_ids]
        elif key == "plugins":
            if isinstance(value, list):
                patch[key] = [v for v in value if isinstance(v, str) and (plugin_ids is None or v in plugin_ids)]
        elif key == "surfaces" and isinstance(value, dict):
            clean = {k: bool(v) for k, v in value.items() if k in SURFACES and isinstance(v, bool)}
            if clean:
                merged = {k: bool(v) for k, v in (current_surfaces or {}).items() if k in SURFACES}
                merged.update(clean)
                merged["web"] = True
                patch[key] = merged
    if not patch:
        return {}
    for field, limit in _PATCH_MAX_LENGTHS.items():
        value = patch.get(field)
        if isinstance(value, str) and len(value) > limit:
            raise HTTPException(
                status_code=422,
                detail={"kind": "field_too_long", "field": field, "limit": limit},
            )
    if "name" in patch:
        try:
            _validated_agent_name(patch["name"])
        except HTTPException:
            del patch["name"]
    return UpdateAgentRequest(**patch).model_dump(exclude_unset=True, exclude_none=True)
