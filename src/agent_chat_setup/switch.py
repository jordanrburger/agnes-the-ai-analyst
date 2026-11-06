from __future__ import annotations

SWITCH = "agent_chat_setup"
DISABLED_CODE = "agent_chat_setup_disabled"


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def require_enabled() -> None:
    from fastapi import HTTPException

    if not enabled():
        raise HTTPException(status_code=404, detail={"code": DISABLED_CODE})
