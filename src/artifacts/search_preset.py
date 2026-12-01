from __future__ import annotations

from typing import Any

CHOICE = "keboola-gpu"
KEY = "keboola_gpu"
SWITCH = "keboola_gpu_search"
NOT_SWITCHED_ON = "Not switched on for this instance. Ask whoever runs your server."
NOT_SET_UP = "Not set up on this instance. Ask whoever runs your server."
STILL_IN_USE = "Still in use: text of documents and artifacts is sent to it. Choose a built-in model to stop."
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


def in_use(search: Any, part: str = "embeddings") -> bool:
    address = _address(_preset(search, part))
    return all(address) and _address(_node(search, part)) == address


def unavailable_reason(search: Any) -> str | None:
    from app.switches import switch_value

    if not switch_value(SWITCH):
        return NOT_SWITCHED_ON
    reranker_url, reranker_model = _address(_preset(search, "reranker"))
    if not all(_address(_preset(search, "embeddings"))) or bool(reranker_url) != bool(reranker_model):
        return NOT_SET_UP
    return None


def selection(search: Any) -> dict[str, dict[str, Any]]:
    presets = {part: _preset(search, part) for part in _PRESET_NAMES}
    return {part: _values(part, preset if all(_address(preset)) else {}) for part, preset in presets.items()}


def removal(search: Any) -> dict[str, dict[str, Any]]:
    if not in_use(search):
        return {}
    return {part: _values(part, {}) for part in _PRESET_NAMES if part == "embeddings" or in_use(search, part)}
