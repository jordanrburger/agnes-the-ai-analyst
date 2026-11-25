from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from src.workflows.engine.executors import StepContext


def role_holder_user_id(ctx: StepContext, binding: str, address: str) -> str | None:
    from src.audit_helpers import log_safe
    from src.people import roles
    from src.people.switch import people_enabled
    from src.repositories import users_repo

    if not people_enabled():
        return None
    owner = users_repo().get_by_id(ctx.owner_user_id) or {}
    try:
        found = roles.resolve(address, owner)
    except roles.RoleRefused:
        return None
    person = found["person"]
    email = str(person["email"])
    user_id = person.get("user_id")
    log_safe(
        user_id=None,
        action="workflow.role.resolve",
        resource=ctx.artifact_id,
        params={
            "run_id": ctx.run_id,
            "step": ctx.step_path,
            "binding": binding,
            "address": address,
            "person": email,
        },
    )
    return str(user_id) if user_id else None
