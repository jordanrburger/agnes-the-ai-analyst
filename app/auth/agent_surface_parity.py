from __future__ import annotations

from collections.abc import Callable

from fastapi import Depends, Request

from app.auth.agent_management import person_agent_credential
from app.auth.dependencies import (
    get_current_user,
    require_human_credential,
    require_own_person_credential,
    require_session_or_user_pat,
    require_session_token,
)

SWITCH = "agent_surface_parity"

Gate = Callable[[Request, dict], dict]


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def parity_gate(off: Gate, on: Gate) -> Callable[..., dict]:
    def _dependency(request: Request, user: dict = Depends(get_current_user)) -> dict:
        return (on if enabled() else off)(request, user)

    return _dependency


require_person_credential_for_agents = parity_gate(require_human_credential, person_agent_credential)
require_person_credential_to_read_own = parity_gate(require_session_or_user_pat(), person_agent_credential)
require_human_credential_to_raise = parity_gate(require_session_token, require_human_credential)
require_session_or_person_credential = parity_gate(require_session_token, person_agent_credential)
require_session_or_own_person_credential = parity_gate(require_session_token, require_own_person_credential)
