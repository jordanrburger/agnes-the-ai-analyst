from __future__ import annotations

from typing import Any

from src.overlay_merge import deep_merge

CHOICE = "keboola-gpu"
KEY = "keboola_gpu"
APPLIED = "keboola_gpu_applied"
SWITCH = "keboola_gpu_search"
NOT_SWITCHED_ON = "Not switched on for this instance. Ask whoever runs your server."
NOT_SET_UP = "Not set up on this instance. Ask whoever runs your server."
STILL_IN_USE = "Still in use: text of documents, artifacts and searches is sent to it. Choose a built-in model to stop."
_PRESET_NAMES = {
    "embeddings": {
        "url": "embeddings_url",
        "model": "embeddings_model",
        "dimensions": "dimensions",
        "timeout_ms": "timeout_ms",
    },
    "reranker": {
        "url": "reranker_url",
        "model": "reranker_model",
        "prompt_template": "reranker_prompt_template",
        "timeout_ms": "timeout_ms",
    },
}
_ADDRESS = ("url", "model")
_DEFAULTS = {"dimensions": 1024, "prompt_template": "none"}


def _node(parent: Any, key: str) -> dict[str, Any]:
    node = parent.get(key) if isinstance(parent, dict) else None
    return node if isinstance(node, dict) else {}


def _address(node: dict[str, Any]) -> tuple[str, str]:
    url, model = (str(node.get(key) or "").strip() for key in _ADDRESS)
    return url, model


def _preset(search: Any, part: str) -> dict[str, Any]:
    source = _node(search, KEY)
    return {field: source.get(name) for field, name in _PRESET_NAMES[part].items()}


def _values(part: str, source: dict[str, Any]) -> dict[str, Any]:
    return {field: source.get(field) or ("" if field in _ADDRESS else None) for field in _PRESET_NAMES[part]}


def in_use(search: Any) -> bool:
    applied = _node(search, APPLIED)
    chosen = selection(search)
    return (
        all(_address(chosen["embeddings"]))
        and _address(_node(search, "embeddings")) == _address(chosen["embeddings"])
        and all(
            _node(applied, part).get(field) == value
            for part, values in chosen.items()
            for field, value in values.items()
        )
    )


def still_applied(search: Any) -> list[str]:
    applied = _node(search, APPLIED)
    return [
        part
        for part in _PRESET_NAMES
        if all(_address(_node(applied, part))) and _address(_node(search, part)) == _address(_node(applied, part))
    ]


def unavailable_reason(search: Any) -> str | None:
    from app.switches import switch_value

    if not switch_value(SWITCH):
        return NOT_SWITCHED_ON
    reranker_url, reranker_model = _address(_preset(search, "reranker"))
    if not all(_address(_preset(search, "embeddings"))) or bool(reranker_url) != bool(reranker_model):
        return NOT_SET_UP
    return None


def selection(search: Any) -> dict[str, dict[str, Any]]:
    filled = {}
    for part in _PRESET_NAMES:
        preset = _preset(search, part)
        set_values = {field: value for field, value in preset.items() if value}
        filled[part] = _values(part, {**_DEFAULTS, **set_values} if all(_address(preset)) else {})
    return filled


def removal(search: Any, sent: dict[str, Any]) -> dict[str, Any]:
    applied = _node(search, APPLIED)
    if not applied:
        return {}
    patch: dict[str, Any] = {}
    for part in still_applied(search):
        active, record = _node(search, part), _node(applied, part)
        patch[part] = {
            field: value for field, value in _values(part, {}).items() if active.get(field) == record.get(field)
        }
        if active.get("provider"):
            patch[part]["provider"] = ""
    if not still_applied(deep_merge(deep_merge(search, patch), sent)):
        patch[APPLIED] = None
    return patch
