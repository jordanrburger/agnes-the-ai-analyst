from __future__ import annotations

from typing import Any

from app.chat import approval_level

SWITCH = "chat_artifact_sharing"
GRANT_KEY = "requested_share"
TOOLS = frozenset({"artifact_share", "artifact_unshare"})


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def grant(
    tool: Any, arguments: dict | None, actor_email: str | None, session_id: str, agent_id: str | None
) -> str | None:
    if not enabled() or not actor_email or approval_level.first_party_name(tool) not in TOOLS:
        return None
    if not isinstance(arguments, dict) or approval_level.is_critical(tool, arguments):
        return None
    if not _own_chat(actor_email, agent_id):
        return None
    return GRANT_KEY if approval_level.is_human_turn(actor_email, session_id, agent_id) else None


def _own_chat(actor_email: str, agent_id: str | None) -> bool:
    from app.api.agent_settings_level import enabled as follows_level

    return not follows_level() or not agent_id or approval_level.owns_agent(actor_email, agent_id)


__all__ = ["GRANT_KEY", "SWITCH", "TOOLS", "enabled", "grant"]
