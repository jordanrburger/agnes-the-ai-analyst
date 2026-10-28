"""Server-side gate and context of the ``workflow-designer`` chat profile.

The designer panel of the workflow page is a chat session bound to ONE
workflow. Nothing about the binding is trusted from the client: creating the
session, resuming it, spawning its runner and every later turn re-check, as
the session's own owner, that workflows are on, the artifact is a live
(non-trashed) workflow and the person still holds manage level on it. A
deputy's view grants nothing. A failed check is a typed
:class:`~app.chat.artifact_companion.CompanionRefused`, never a fallback to an
ordinary chat.
"""

from __future__ import annotations

import dataclasses
from typing import Any

from app.chat.artifact_companion import CompanionRefused
from app.chat.profiles import WORKFLOW_DESIGNER_SLUG, ChatProfile, get_profile

SENDER_MISMATCH = "companion_sender_mismatch"


class _DesignerContext:
    def __init__(self, **raw: Any) -> None:
        from pydantic import BaseModel, Field

        class _Model(BaseModel):
            artifact_id: str = Field(min_length=1, max_length=64)

        self.artifact_id = _Model(**raw).artifact_id


def require_designer_access(artifact_id: str, user: dict[str, Any]) -> dict[str, Any]:
    from app import instance_config
    from app.artifacts import access
    from src.repositories import artifacts_repo, workflows_repo

    if not instance_config.get_agent_workflows_enabled() or not access.artifacts_enabled():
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

    head = workflows_repo().latest_version(pub["id"])
    active = workflow_activations_repo().get_active(pub["id"])
    head_number = head["version_number"] if head else None
    active_number = active["version_number"] if active else None
    return (
        f"This conversation is the designer panel of the workflow with id {pub['id']} "
        f"(head version {head_number}, active version {active_number if active_number else 'none'}). "
        "Start by reading it with workflow_show."
    )


def render_context(context: dict[str, Any], user: dict[str, Any]) -> str:
    from app.chat.session_principal_guard import deny_principal

    deny_principal(user)
    ctx = _DesignerContext(**context)
    try:
        return _context_text(require_designer_access(ctx.artifact_id, user))
    except CompanionRefused as refused:
        raise refused.http() from refused


def check_session(session: Any, sender: str | None = None) -> dict[str, Any]:
    from src.repositories import users_repo

    owner_email = getattr(session, "user_email", None)
    if sender is not None and sender != owner_email:
        raise CompanionRefused(SENDER_MISMATCH, 403)
    subject = getattr(session, "profile_subject_id", None)
    if not subject:
        raise CompanionRefused("artifact_not_found", 404)
    user = users_repo().get_by_email(owner_email) if owner_email else None
    if not user:
        raise CompanionRefused("artifact_not_found", 404)
    return require_designer_access(subject, user)


def resolve_session(session: Any) -> ChatProfile:
    profile = get_profile(WORKFLOW_DESIGNER_SLUG)
    assert profile is not None
    pub = check_session(session)
    text = _context_text(pub)
    return dataclasses.replace(profile, claude_md=profile.claude_md.rstrip() + "\n\n" + text.strip() + "\n")


def is_designer_session(session: Any) -> bool:
    return getattr(session, "profile", None) == WORKFLOW_DESIGNER_SLUG
