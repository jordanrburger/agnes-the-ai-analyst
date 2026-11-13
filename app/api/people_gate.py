from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from src.people.switch import capabilities_enabled, people_enabled
from src.repositories import RequiresPostgresBackend, use_pg


def require_people() -> None:
    if not use_pg():
        raise RequiresPostgresBackend("people")
    if not people_enabled():
        raise HTTPException(
            status_code=409,
            detail={"error": "people_disabled", "message": "the People section is switched off on this instance"},
        )


def require_capabilities() -> None:
    if not use_pg():
        raise RequiresPostgresBackend("capabilities")
    if not capabilities_enabled():
        raise HTTPException(
            status_code=409,
            detail={"error": "capabilities_disabled", "message": "Capabilities are switched off on this instance"},
        )


def sees_private_agents(user: Any) -> bool:
    from app.auth.access import is_admin_session
    from app.auth.super_admin import admin_reaches_private_content

    return is_admin_session(user) and admin_reaches_private_content(user)


def acting_user_id(user: Any) -> str | None:
    from app.auth.session_principal import AgentPrincipal

    if isinstance(user, AgentPrincipal):
        return user.caller_user_id or user.owner_user_id or None
    if isinstance(user, dict) and user.get("id"):
        return str(user["id"])
    return None


def shared_run(user: Any) -> bool:
    from app.auth.session_principal import AgentPrincipal

    return (
        isinstance(user, AgentPrincipal)
        and bool(user.caller_user_id)
        and str(user.caller_user_id) != str(user.owner_user_id)
    )


def refuse_shared_run(user: Any, what: str) -> None:
    from app.auth.agent_management import PERSON_CREDENTIAL_REQUIRED

    if shared_run(user):
        raise HTTPException(
            status_code=403,
            detail={
                "code": PERSON_CREDENTIAL_REQUIRED,
                "message": f"An agent shared with you does not read your {what}; the person reads them themselves.",
            },
        )
