from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

Mode = Literal["off", "engine_only", "full"]


def mode() -> Mode:
    from app.switches import switch_value

    if switch_value("agent_workflows"):
        return "full"
    if switch_value("agent_workflows_engine"):
        return "engine_only"
    return "off"


def engine_on() -> bool:
    return mode() != "off"


def visible() -> bool:
    return mode() == "full"


def surfaces_on_for(user: Any) -> bool:
    current = mode()
    return current == "full" or (current == "engine_only" and _is_admin(user))


def workflow_filter(user: Any) -> Callable[[dict[str, Any]], bool]:
    current = mode()
    if current == "full":
        return lambda workflow: True
    owner = instance_owner_id() if current == "engine_only" and _is_admin(user) else None
    if owner is None:
        return lambda workflow: False
    return lambda workflow: workflow.get("owner_user_id") == owner


def can_see(user: Any, workflow: dict[str, Any] | None) -> bool:
    return workflow is not None and workflow_filter(user)(workflow)


def instance_owner_id() -> str | None:
    from app.auth.system_users import AGNES_INSTANCE_USER_EMAIL
    from src.repositories import users_repo
    from src.service_accounts import SYSTEM_IDENTITY_KIND

    user = users_repo().get_by_email(AGNES_INSTANCE_USER_EMAIL)
    if not user or user.get("kind") != SYSTEM_IDENTITY_KIND:
        return None
    return user["id"]


def _is_admin(user: Any) -> bool:
    from app.auth.access import is_admin_session

    return is_admin_session(user)
