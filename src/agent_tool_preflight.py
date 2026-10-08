from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

REASON_TEXT = {
    "owner_only": "its owner kept this connection's sign-in to themselves",
    "no_grant": "your groups have no grant on this tool; ask an admin for the connection's group",
    "source_hidden": "this connection is not visible to your groups; ask an admin",
    "sign_in_unavailable": "how this connection signs in could not be checked right now",
}


def tools_unavailable_to_caller(agent: dict[str, Any], caller_user_id: str | None) -> list[dict[str, Any]]:
    owner_id = str(agent.get("owner_user_id") or "")
    if not caller_user_id or not owner_id or str(caller_user_id) == owner_id:
        return []
    try:
        return _diff_owner_and_caller_views(agent, owner_id, str(caller_user_id))
    except Exception:
        logger.warning(
            "could not resolve the tools agent %s withholds from %s", agent.get("id"), caller_user_id, exc_info=True
        )
        return []


def _diff_owner_and_caller_views(agent: dict[str, Any], owner_id: str, caller_user_id: str) -> list[dict[str, Any]]:
    from app.api.mcp_passthrough import _visible_passthrough_tools
    from app.api.mcp_policy import CallerAuthority, _frozen_modes, agent_sign_in_modes
    from src.repositories import mcp_sources_repo

    agent_id = str(agent["id"])
    owner_view = CallerAuthority(user_id=owner_id, is_admin=False, agent_id=agent_id, restricted=True)
    caller_view = CallerAuthority(
        user_id=owner_id,
        is_admin=False,
        agent_id=agent_id,
        restricted=True,
        driven_by_non_owner=True,
        driver_user_id=caller_user_id,
        sign_in_modes=_frozen_modes(agent_sign_in_modes(agent_id)),
    )
    reachable = {t["tool_id"] for t in _visible_passthrough_tools(caller_view)}
    withheld = [t for t in _visible_passthrough_tools(owner_view) if t["tool_id"] not in reachable]
    if not withheld:
        return []
    from app.api.mcp_policy import mcp_source_is_visible_to, user_may_use_tool
    from app.auth.access import is_user_admin

    caller_is_admin = is_user_admin(caller_user_id)
    sources = {s["id"]: s for s in mcp_sources_repo().list_all()}
    out = []
    for tool in withheld:
        source = sources.get(tool.get("source_id")) or {}
        reason = _reason(tool, source, caller_view)
        source_visible = caller_is_admin or mcp_source_is_visible_to(caller_user_id, tool.get("source_id"))
        tool_visible = caller_is_admin or user_may_use_tool(tool, caller_user_id)
        out.append(
            {
                "tool_id": tool["tool_id"] if tool_visible else None,
                "name": tool.get("exposed_name") if tool_visible else None,
                "source_id": tool.get("source_id") if source_visible else None,
                "source_name": (source.get("name") or tool.get("source_id")) if source_visible else None,
                "reason": reason,
                "detail": REASON_TEXT[reason],
            }
        )
    return sorted(out, key=lambda t: (str(t["source_name"]), str(t["name"])))


def describe_withheld(tool: dict[str, Any]) -> str:
    source = tool.get("source_name") or "a connection you cannot see"
    name = f"`{tool['name']}`" if tool.get("name") else "a tool"
    return f"{name} ({source}): {tool['detail']}"


def _reason(tool: dict[str, Any], source: dict[str, Any], caller_view: Any) -> str:
    from app.api.mcp_policy import mcp_source_is_visible_to, sign_in_plan
    from src.agent_credentials import AgentCredentialUnavailable
    from src.repositories import tool_registry_repo

    try:
        user_id, uses_driver_login = sign_in_plan(source, caller_view)
    except AgentCredentialUnavailable:
        return "sign_in_unavailable"
    if user_id is None:
        return "owner_only"
    if not uses_driver_login:
        return "source_hidden"
    if not mcp_source_is_visible_to(user_id, tool.get("source_id")):
        return "source_hidden"
    from app.auth.access import _user_group_ids

    if not tool_registry_repo().is_granted_to_groups(tool.get("tool_id"), list(_user_group_ids(user_id))):
        return "no_grant"
    return "source_hidden"


def unavailable_tools_section(unavailable: list[dict[str, Any]]) -> str:
    if not unavailable:
        return ""
    lines = [
        "\n\n## Tools this agent lists that the current user cannot use\n\n",
        "The person you are talking to is not this agent's owner, and these of the agent's tools are not ",
        "available to them in this conversation:\n",
    ]
    for t in unavailable:
        lines.append(f"- {describe_withheld(t)}\n")
    lines.append(
        "\nWhen a request needs one of them, say so in your first reply, naming the tool, the connection and the "
        "reason above, instead of trying it or discovering it later. Do not call them."
    )
    return "".join(lines)
