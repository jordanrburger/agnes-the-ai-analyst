from __future__ import annotations

from typing import Any

AGENT_PAT_KIND = "agent_pat"


def human_actor(actor: Any) -> tuple[str | None, str | None]:
    if actor is None:
        return None, None
    if isinstance(actor, dict):
        user_id = actor.get("id") or actor.get("user_id")
        agent_id = actor.get("agent_id")
        return (str(user_id) if user_id else None), (str(agent_id) if agent_id else None)
    from app.artifacts.access import human_id

    try:
        user_id = human_id(actor)
    except (AttributeError, KeyError, TypeError, IndexError):
        user_id = None
    agent_id = getattr(actor, "agent_id", None)
    return (user_id or None), (str(agent_id) if agent_id else None)


def is_agent_credential(actor: Any) -> bool:
    if actor is None:
        return False
    from app.auth.session_principal import PRINCIPAL_TYPES

    if isinstance(actor, PRINCIPAL_TYPES):
        return True
    if isinstance(actor, dict):
        return bool(
            actor.get("principal") is not None
            or actor.get("agent_id")
            or AGENT_PAT_KIND in (actor.get("pat_kind"), actor.get("token_type"))
        )
    return bool(getattr(actor, "agent_id", None))
