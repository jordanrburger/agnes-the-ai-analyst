from __future__ import annotations

from fastapi import Depends, Request

from app.auth.agent_management import person_agent_credential
from app.auth.dependencies import get_current_user, require_human_credential

SWITCH = "agent_surface_parity"


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def require_person_credential_for_agents(request: Request, user: dict = Depends(get_current_user)) -> dict:
    if not enabled():
        return require_human_credential(request, user)
    return person_agent_credential(request, user)
