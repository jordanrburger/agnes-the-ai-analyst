from __future__ import annotations

from typing import Any

from fastapi import Depends, HTTPException, Request, status

from app.auth.dependencies import (
    _own_person_credential_base,
    _refuse_sandbox,
    get_current_user,
    is_person_token_payload,
    request_credential_token,
    require_session_or_user_pat,
    require_session_token,
)
from app.auth.jwt import verify_token_allow_expired

PERSON_CREDENTIAL_REQUIRED = "person_credential_required"
FULL_SURFACE_REQUIRED = "full_surface_credential_required"

CONTROL_FIELDS: frozenset[str] = frozenset(
    {
        "model",
        "token_budget_monthly",
        "run_review",
        "action_policy",
        "sign_in_modes",
        "plugins_mode",
        "connections_mode",
        "tables_mode",
        "memory_mode",
        "memory_write_mode",
    }
)

_editor_base = require_session_or_user_pat()


def is_person_agent_payload(payload: dict[str, Any] | None) -> bool:
    if not payload or payload.get("chat_session_id"):
        return False
    if payload.get("typ") == "session" and payload.get("scope") == "mcp-oauth":
        return True
    return is_person_token_payload(payload)


def is_person_agent_token(token: str | None) -> bool:
    if not token:
        return False
    return is_person_agent_payload(verify_token_allow_expired(token))


def _switch_on() -> bool:
    from src.agent_chat_setup.switch import enabled

    return enabled()


def _person_agent_credential(request: Request, user: dict) -> dict:
    from src.service_accounts import is_person

    user = _refuse_sandbox(request, _own_person_credential_base(request, user))
    token = request_credential_token(request)
    if token is None:
        return user
    if not is_person_agent_token(token) or not is_person(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": PERSON_CREDENTIAL_REQUIRED,
                "message": "Only a person can do this: in the web UI, with their own personal token, "
                "or through their Claude connector. An agent run cannot.",
            },
        )
    return user


def refuse_restricted_control_fields(user: dict, supplied: set[str]) -> None:
    surface = user.get("credential_surface")
    if surface in (None, "all"):
        return
    controls = sorted(supplied & CONTROL_FIELDS)
    if controls:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": FULL_SURFACE_REQUIRED,
                "fields": controls,
                "message": "Spending and access controls need the web UI or your own full-surface personal token.",
            },
        )


def require_agent_creator(request: Request, user: dict = Depends(get_current_user)) -> dict:
    if not _switch_on():
        return require_session_token(request, user)
    return _person_agent_credential(request, user)


def require_agent_editor(request: Request, user: dict = Depends(get_current_user)) -> dict:
    if not _switch_on():
        return _editor_base(request, user)
    return _person_agent_credential(request, user)


def require_person_credential(request: Request, user: dict = Depends(get_current_user)) -> dict:
    return _person_agent_credential(request, user)
