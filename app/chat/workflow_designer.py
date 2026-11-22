from __future__ import annotations

import dataclasses
from typing import Any

from app.chat.artifact_companion import CompanionRefused
from app.chat.profiles import WORKFLOW_DESIGNER_SLUG, ChatProfile, get_profile

SENDER_MISMATCH = "companion_sender_mismatch"
SERVICE_WORKFLOW_NOTE = (
    " It is a service workflow, which runs as Agnes. The credential of this chat cannot read, check or save it, so "
    "workflow_show, workflow_validate, workflow_update and workflow_readiness are refused: work from the working copy "
    "in each message and propose every change with workflow_edit_preview, which answers handed_to_page. The page "
    "checks and applies your operations with the signed-in admin's own session and shows any problem in the diagram."
)
SERVICE_WORKFLOW_PROPOSAL = (
    "This is a service workflow, and the credential of this chat cannot check or change it. The page checks these "
    "operations and applies them to the unsaved copy with the signed-in admin's own session, and shows any problem "
    "in the diagram; nothing is saved."
)


class _DesignerContext:
    def __init__(self, **raw: Any) -> None:
        from pydantic import BaseModel, Field

        class _Model(BaseModel):
            artifact_id: str = Field(min_length=1, max_length=64)

        self.artifact_id = _Model(**raw).artifact_id


def require_designer_access(artifact_id: str, user: dict[str, Any]) -> dict[str, Any]:
    from app.artifacts import access
    from src.repositories import artifacts_repo, workflows_repo
    from src.workflows import exposure

    if not exposure.visible() or not access.artifacts_enabled():
        raise CompanionRefused("feature_disabled", 404)
    pub = artifacts_repo().get(artifact_id)
    level = access.effective_level(user, pub) if pub else None
    if pub is None or level is None or workflows_repo().get(pub["id"]) is None:
        raise CompanionRefused("artifact_not_found", 404)
    if pub.get("status") == "trashed":
        raise CompanionRefused("workflow_trashed", 409)
    if not access.at_least(level, "manage"):
        raise CompanionRefused("workflow_editor_required", 403)
    return pub


def _context_text(pub: dict[str, Any]) -> str:
    from src.repositories import workflow_activations_repo, workflows_repo
    from src.workflows import exposure

    head = workflows_repo().latest_version(pub["id"])
    active = workflow_activations_repo().get_active(pub["id"])
    head_number = head["version_number"] if head else None
    active_number = active["version_number"] if active else None
    text = (
        f"This conversation is the designer panel of the workflow with id {pub['id']} "
        f"(head version {head_number}, active version {active_number if active_number else 'none'})."
    )
    if exposure.is_instance_workflow(workflows_repo().get(pub["id"])):
        return text + SERVICE_WORKFLOW_NOTE
    return text + " Start by reading it with workflow_show."


def render_context(context: dict[str, Any], user: dict[str, Any]) -> str:
    from app.chat.session_principal_guard import deny_principal

    deny_principal(user)
    ctx = _DesignerContext(**context)
    try:
        return _context_text(require_designer_access(ctx.artifact_id, user))
    except CompanionRefused as refused:
        raise refused.http() from refused


def _session_owner(session: Any) -> dict[str, Any] | None:
    from app.auth.access import is_user_admin
    from app.auth.elevation import elevation_paused
    from src.repositories import users_repo

    owner_email = getattr(session, "user_email", None)
    user = users_repo().get_by_email(owner_email) if owner_email else None
    if not user:
        return None
    admin = is_user_admin(str(user["id"])) and not elevation_paused(str(user["id"]))
    return {**user, "is_admin": admin}


def check_session(session: Any, sender: str | None = None) -> dict[str, Any]:
    owner_email = getattr(session, "user_email", None)
    if sender is not None and sender != owner_email:
        raise CompanionRefused(SENDER_MISMATCH, 403)
    subject = getattr(session, "profile_subject_id", None)
    if not subject:
        raise CompanionRefused("artifact_not_found", 404)
    user = _session_owner(session)
    if not user:
        raise CompanionRefused("artifact_not_found", 404)
    return require_designer_access(subject, user)


def resolve_session(session: Any) -> ChatProfile:
    profile = get_profile(WORKFLOW_DESIGNER_SLUG)
    assert profile is not None
    pub = check_session(session)
    text = _context_text(pub)
    return dataclasses.replace(profile, claude_md=profile.claude_md.rstrip() + "\n\n" + text.strip() + "\n")


def _admin_member(user_id: str) -> bool:
    from app.auth.access import _get_group_id_by_name, _user_group_ids
    from app.auth.super_admin import is_super_admin_in_mode, user_reaches_private_content
    from src.db import SYSTEM_ADMIN_GROUP

    admin_group = _get_group_id_by_name(SYSTEM_ADMIN_GROUP)
    member = admin_group is not None and admin_group in _user_group_ids(user_id)
    return (member or is_super_admin_in_mode(user_id)) and user_reaches_private_content(user_id)


def check_proposal(session_id: str, artifact_id: str, caller_id: str) -> None:
    from app.artifacts import access
    from src.repositories import artifacts_repo, chat_session_repo, workflows_repo
    from src.workflows import exposure

    session = chat_session_repo().get_session(session_id)
    owner = _session_owner(session) if session is not None else None
    if (
        session is None
        or owner is None
        or not is_designer_session(session)
        or getattr(session, "profile_subject_id", None) != artifact_id
        or str(owner["id"]) != caller_id
        or not exposure.visible()
        or not exposure.instance_ops_on()
        or not access.artifacts_enabled()
        or not _admin_member(caller_id)
    ):
        raise CompanionRefused("artifact_not_found", 404)
    pub = artifacts_repo().get(artifact_id)
    if pub is None or pub.get("status") == "trashed":
        raise CompanionRefused("artifact_not_found", 404)
    if not exposure.is_instance_workflow(workflows_repo().get(artifact_id)):
        raise CompanionRefused("artifact_not_found", 404)


def is_designer_session(session: Any) -> bool:
    return getattr(session, "profile", None) == WORKFLOW_DESIGNER_SLUG
