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
    admin = is_instance_admin(user, stopping=True)
    if mode() != "engine_only":
        if admin:
            return lambda workflow: True
        hidden = instance_owner_id()
        return lambda workflow: hidden is None or workflow.get("owner_user_id") != hidden
    owner = instance_owner_id() if admin else None
    if owner is None:
        return lambda workflow: False
    return lambda workflow: workflow.get("owner_user_id") == owner


def instance_ops_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value("agent_workflows_engine"))


def is_instance_workflow(workflow: dict[str, Any] | None) -> bool:
    if not workflow or workflow.get("owner_user_id") is None:
        return False
    return workflow["owner_user_id"] == instance_owner_id()


def is_instance_owner(user_id: str | None) -> bool:
    return user_id is not None and user_id == instance_owner_id()


def is_instance_admin(user: Any, *, stopping: bool = False) -> bool:
    from app.auth.session_principal import PRINCIPAL_TYPES
    from src.service_accounts import is_person

    if user is None or isinstance(user, PRINCIPAL_TYPES):
        return False
    if not isinstance(user, dict) or not is_person(user):
        return False
    from app.artifacts.access import admin_sees_every_artifact

    return (stopping or instance_ops_on()) and admin_sees_every_artifact(user)


def instance_admin_refusal(user: Any) -> dict[str, str] | None:
    from app.auth.access import FULL_SURFACE_ADMIN_MESSAGE
    from app.auth.session_principal import PRINCIPAL_TYPES
    from app.auth.super_admin import SUPER_ADMIN_REQUIRED, SUPER_ADMINS_HINT, admin_reaches_private_content
    from src.rbac import _credential_surface
    from src.service_accounts import is_person

    if user is None or isinstance(user, PRINCIPAL_TYPES) or not isinstance(user, dict) or not is_person(user):
        return None
    if not _is_admin(user):
        return None
    if _credential_surface(user) != "all":
        return {"error": "not_eligible", "reason": "stack_surface_credential", "message": FULL_SURFACE_ADMIN_MESSAGE}
    if not admin_reaches_private_content(user):
        return {
            "error": "not_eligible",
            "reason": SUPER_ADMIN_REQUIRED,
            "message": "With super admin mode on, only a super admin works with instance workflows. "
            + SUPER_ADMINS_HINT,
        }
    return None


def authoring_on_for(user: Any, *, instance: bool) -> bool:
    if visible():
        return not instance or is_instance_admin(user)
    return instance and engine_on() and is_instance_admin(user)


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
