from __future__ import annotations

from typing import Any

from src.workflows import rights


def _find(sources: list[dict[str, Any]], connection: str) -> dict[str, Any] | None:
    for source in sources:
        if source["id"] == connection:
            return source
    named = [source for source in sources if source.get("name") == connection]
    if len(named) == 1:
        return named[0]
    folded = [source for source in sources if str(source.get("name") or "").casefold() == connection.casefold()]
    return folded[0] if len(folded) == 1 else None


def tools_for_editor(user: Any, connection: str) -> dict[str, Any] | None:
    from app.api.mcp_passthrough import callable_passthrough_tools
    from app.api.mcp_policy import caller_authority, uses_personal_login
    from src.repositories import mcp_sources_repo

    visible = callable_passthrough_tools(user)
    source_ids = {tool.get("source_id") for tool, _ in visible}
    sources = [source for source in mcp_sources_repo().list_all(enabled_only=True) if source["id"] in source_ids]
    source = _find(sources, connection)
    if source is None:
        return None
    tools = [
        {
            "name": tool["original_name"],
            "description": tool.get("description") or "",
            "input_schema": tool.get("input_schema") or {},
            "read_only": rights.marked_read_only(tool),
            "mutating": bool(tool.get("mutating")),
            "may_call": may_call,
        }
        for tool, may_call in visible
        if tool.get("source_id") == source["id"]
    ]
    tools.sort(key=lambda tool: tool["name"])
    return {
        "source": {
            "id": source["id"],
            "name": source.get("name") or source["id"],
            "personal_login": uses_personal_login(source),
            "connected": rights.person_connected(source, caller_authority(user).user_id),
        },
        "tools": tools,
    }
