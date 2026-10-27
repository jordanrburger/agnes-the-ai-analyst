from __future__ import annotations

from typing import Any

ALWAYS_LOAD_META_KEY = "anthropic/alwaysLoad"

_EVERYDAY_TOOLS = frozenset(
    {
        "whoami",
        "catalog",
        "schema",
        "describe",
        "query",
        "get_semantic_context",
        "metric_get",
    }
)


def tool_search_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("chat_tool_search"))


def always_loaded_tool_names() -> frozenset[str]:
    from app.chat.runner import _POSTING_TOOLS
    from app.instance_config import get_value

    configured = get_value("chat", "tool_search_always_load", default=None)
    extra = {str(name).strip() for name in configured if str(name).strip()} if isinstance(configured, list) else set()
    return frozenset(name.rsplit("__", 1)[-1] for name in _POSTING_TOOLS) | _EVERYDAY_TOOLS | extra


def _marked(tool: Any, names: frozenset[str]) -> Any:
    if isinstance(tool, dict):
        if tool.get("name") not in names:
            return tool
        return {**tool, "_meta": {**(tool.get("_meta") or {}), ALWAYS_LOAD_META_KEY: True}}
    if getattr(tool, "name", None) not in names or not hasattr(tool, "model_copy"):
        return tool
    return tool.model_copy(update={"meta": {**(getattr(tool, "meta", None) or {}), ALWAYS_LOAD_META_KEY: True}})


def mark_always_loaded(result: Any, names: frozenset[str]) -> Any:
    if isinstance(result, dict):
        tools = result.get("tools")
        if not isinstance(tools, list):
            return result
        return {**result, "tools": [_marked(tool, names) for tool in tools]}
    tools = getattr(result, "tools", None)
    if not isinstance(tools, list) or not hasattr(result, "model_copy"):
        return result
    return result.model_copy(update={"tools": [_marked(tool, names) for tool in tools]})
