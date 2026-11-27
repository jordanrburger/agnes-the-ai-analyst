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


_DESIGNER_TOOLS = frozenset(
    {
        "workflow_show",
        "workflow_dsl",
        "workflow_edit_preview",
        "workflow_validate",
        "workflow_update",
        "workflow_readiness",
        "workflow_run_show",
        "workflow_runs",
        "collections_list",
        "collection_get",
        "artifact_settings",
        "tool_docs",
    }
)


def tool_search_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("chat_tool_search"))


def always_loaded_tool_names(chat_session_id: str | None = None) -> frozenset[str]:
    from app.chat.runner import _POSTING_TOOLS
    from app.instance_config import get_value

    designer = _DESIGNER_TOOLS if _is_designer(chat_session_id) else frozenset()
    if not tool_search_enabled():
        return designer
    configured = get_value("chat", "tool_search_always_load", default=None)
    extra = {str(name).strip() for name in configured if str(name).strip()} if isinstance(configured, list) else set()
    return frozenset(name.rsplit("__", 1)[-1] for name in _POSTING_TOOLS) | _EVERYDAY_TOOLS | extra | designer


def _is_designer(chat_session_id: str | None) -> bool:
    if not chat_session_id:
        return False
    from app.chat.workflow_designer import is_designer_session
    from src.repositories import chat_session_repo

    return is_designer_session(chat_session_repo().get_session(chat_session_id))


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
