from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException

from src.people.switch import people_enabled
from src.repositories import RequiresPostgresBackend, use_pg


def require_people() -> None:
    _require_people(keep_code=False)


def require_people_for_agent_route() -> None:
    _require_people(keep_code=True)


def _require_people(*, keep_code: bool) -> None:
    if not use_pg():
        raise RequiresPostgresBackend("people")
    if not people_enabled():
        detail = {"error": "people_disabled", "message": "the People section is switched off on this instance"}
        if keep_code:
            detail["code"] = "people_disabled"
        raise HTTPException(status_code=409, detail=detail)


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


@dataclass(frozen=True)
class Viewer:
    caller: dict[str, Any]
    visible_agents: set[str] | None
    own_agents: set[str] | None


def people_viewer(user: Any) -> Viewer:
    from app.auth.session_principal import AgentPrincipal
    from src.people.place import visible_agent_ids
    from src.repositories import users_repo

    if isinstance(user, dict):
        return Viewer(user, None, None)
    acting = acting_user_id(user)
    caller = (users_repo().get_by_id(acting) if acting else None) or {}
    if not isinstance(user, AgentPrincipal):
        return Viewer(caller, set(), set())
    visible = visible_agent_ids(str(caller.get("id") or "")) if caller else set()
    if shared_run(user):
        return Viewer({"email": caller.get("email")}, visible & visible_agent_ids(str(user.owner_user_id)), set())
    return Viewer(caller, visible, {str(user.agent_id)})
