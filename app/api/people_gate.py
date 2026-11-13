from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import HTTPException

from app.switches import switch_value, unmet_requirement
from src.people.switch import capabilities_enabled, people_enabled
from src.repositories import RequiresPostgresBackend, use_pg


_NOUNS = {"directory": "the Directory", "people": "the People section"}
_SUBJECTS = {
    "people": "the People section is",
    "capabilities": "Capabilities are",
    "directory_sync": "Directory sync is",
}


def prerequisite_message(name: str, value: Callable[[str], bool] | None = None) -> str | None:
    needed = unmet_requirement(name, value or (lambda n: bool(switch_value(n))))
    if needed is None:
        return None
    return f"{_SUBJECTS[name]} switched on but need{'' if name == 'capabilities' else 's'} {_NOUNS[needed]}, which is switched off"


def require_people() -> None:
    _require_people(keep_code=False)


def require_people_for_agent_route() -> None:
    _require_people(keep_code=True)


def _require_people(*, keep_code: bool) -> None:
    if not use_pg():
        raise RequiresPostgresBackend("people")
    if not people_enabled():
        message = prerequisite_message("people") if switch_value("people") else None
        message = message or "the People section is switched off on this instance"
        detail = {"error": "people_disabled", "message": message}
        if keep_code:
            detail["code"] = "people_disabled"
        raise HTTPException(status_code=409, detail=detail)


def require_capabilities() -> None:
    if not use_pg():
        raise RequiresPostgresBackend("capabilities")
    if not capabilities_enabled():
        message = prerequisite_message("capabilities") if switch_value("capabilities") else None
        message = message or "Capabilities are switched off on this instance"
        raise HTTPException(status_code=409, detail={"error": "capabilities_disabled", "message": message})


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
