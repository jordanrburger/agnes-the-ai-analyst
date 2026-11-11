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


def acting_user_id(user: Any) -> str | None:
    from app.auth.session_principal import AgentPrincipal

    if isinstance(user, AgentPrincipal):
        return user.caller_user_id or user.owner_user_id or None
    if isinstance(user, dict) and user.get("id"):
        return str(user["id"])
    return None
