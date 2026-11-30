from __future__ import annotations

SWITCH = "agent_chat_setup"
DISABLED_CODE = "agent_chat_setup_disabled"
OPENS_READY_SWITCH = "agent_opens_ready"


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def available() -> bool:
    from app.chat.agent_conversations import conversations_enabled
    from app.instance_config import get_agent_profiles_enabled

    return enabled() and conversations_enabled() and get_agent_profiles_enabled()


def require_enabled() -> None:
    from fastapi import HTTPException

    if not enabled():
        raise HTTPException(status_code=404, detail={"code": DISABLED_CODE})


def opens_ready() -> bool:
    from app.switches import switch_value

    return bool(switch_value(OPENS_READY_SWITCH))
