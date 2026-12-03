from __future__ import annotations

from collections.abc import Callable

from fastapi import Depends, HTTPException, Request

from app.auth.agent_management import person_agent_credential
from app.auth.dependencies import (
    get_current_user,
    require_human_credential,
    require_own_person_credential,
)

Gate = Callable[[Request, dict], dict]


def person_gate(gate: Gate) -> Callable[..., dict]:
    def _dependency(request: Request, user: dict = Depends(get_current_user)) -> dict:
        return gate(request, user)

    return _dependency


require_person_credential_for_agents = person_gate(person_agent_credential)
require_person_credential_to_read_own = person_gate(person_agent_credential)


def human_person_credential(request: Request, user: dict) -> dict:
    from src.service_accounts import is_person

    user = require_human_credential(request, user)
    if not is_person(user):
        raise HTTPException(
            status_code=403,
            detail={
                "code": "person_credential_required",
                "message": "Only a person can do this: in the web UI or with their own full-surface personal token.",
            },
        )
    return user


require_human_credential_to_raise = person_gate(human_person_credential)
require_session_or_person_credential = person_gate(person_agent_credential)
require_session_or_own_person_credential = person_gate(require_own_person_credential)
