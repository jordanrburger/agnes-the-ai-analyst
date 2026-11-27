from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

PROMPT_FREE_TOOLS = frozenset({"artifact_create", "artifact_update"})
SETTINGS_TOOL = "artifact_settings"
AGENT_HANDOFF_TOOL = "agent_ask"
AGENT_MESSAGE_TOOL = "message_agent"
REMEMBER_TOOL = "remember"
ORGANIZATION_SCOPE = "organization"


def autopilot_remember(tool: str | None, arguments: dict | None) -> bool:
    if tool != REMEMBER_TOOL or not isinstance(arguments, dict) or arguments.get("scope") != ORGANIZATION_SCOPE:
        return False
    from src.corporate_memory.autopilot import autopilot_on

    return autopilot_on()


def skips_prompt(tool: str | None, arguments: dict | None, user: Any) -> bool:
    if tool not in PROMPT_FREE_TOOLS or not isinstance(arguments, dict) or not isinstance(user, dict):
        return False
    try:
        if tool == "artifact_create":
            return _creates_private_artifact(arguments)
        return _updates_own_private_artifact(arguments, user)
    except Exception:
        logger.debug("approval policy lookup failed; keeping the approval card", exc_info=True)
        return False


def keeps_settings(tool: str | None, arguments: dict | None, user: Any) -> bool:
    if tool != SETTINGS_TOOL or not isinstance(arguments, dict) or not isinstance(user, dict):
        return False
    try:
        return _sends_only_the_stored_title(arguments, user)
    except Exception:
        logger.debug("settings approval lookup failed; keeping the approval card", exc_info=True)
        return False


def _sends_only_the_stored_title(arguments: dict, user: dict) -> bool:
    from app.artifacts import access
    from src.artifacts.refs import ArtifactRefError

    sent = {name: value for name, value in arguments.items() if name != "artifact_id" and value is not None}
    title = sent.get("title")
    ref = arguments.get("artifact_id")
    if set(sent) != {"title"} or not isinstance(title, str) or not isinstance(ref, str) or not ref.strip():
        return False
    try:
        token = access.ref_token(ref, user)
    except ArtifactRefError:
        return False
    artifact = access.resolve_agent_artifact(token)
    if not artifact or artifact.get("status") == "trashed":
        return False
    if artifact.get("owner_user_id") != access.human_id(user) or _shared_with_anyone(str(artifact["id"])):
        return False
    return str(artifact.get("title") or "") == title.strip() != ""


def skips_working_copy_edit(arguments: dict | None, user: Any, bound_ref: str | None) -> bool:
    if not isinstance(arguments, dict) or arguments.get("to") != "working_copy" or not bound_ref:
        return False
    try:
        from app.artifacts import access
        from src.artifacts import agnes_working_copy
        from src.artifacts.refs import ArtifactRefError, parse_artifact_ref

        ref = arguments.get("artifact_id")
        if not isinstance(ref, str) or not ref.strip():
            return False
        _kind, token = parse_artifact_ref(ref)
        _bound_kind, bound_token = parse_artifact_ref(bound_ref)
        artifact = access.resolve_agent_artifact(token)
        bound = access.resolve_agent_artifact(bound_token)
        if not artifact or not bound or artifact.get("id") != bound.get("id"):
            return False
        if artifact.get("status") == "trashed" or not agnes_working_copy.enabled(artifact):
            return False
        return access.at_least(access.effective_level(user, artifact), "manage")
    except ArtifactRefError:
        return False
    except Exception:
        logger.debug("working copy approval lookup failed; keeping the approval card", exc_info=True)
        return False


def _creates_private_artifact(arguments: dict) -> bool:
    from app.instance_config import artifacts_config

    if arguments.get("data_settings"):
        return False
    visibility = arguments.get("visibility") or artifacts_config()["default_visibility"]
    return visibility == "instance"


def _updates_own_private_artifact(arguments: dict, user: dict) -> bool:
    from app.artifacts import access
    from src.artifacts.refs import ArtifactRefError

    ref = arguments.get("artifact_id")
    if not isinstance(ref, str) or not ref.strip():
        return False
    try:
        token = access.ref_token(ref, user)
    except ArtifactRefError:
        return False
    artifact = access.resolve_agent_artifact(token)
    if not artifact or artifact.get("status") == "trashed" or artifact.get("visibility") != "instance":
        return False
    if artifact.get("instance_audience") != "shared":
        return False
    if artifact.get("owner_user_id") != access.human_id(user):
        return False
    return not _shared_with_anyone(str(artifact["id"]))


def _shared_with_anyone(artifact_id: str) -> bool:
    from src.repositories import artifacts_repo, resource_grants_repo

    repo = artifacts_repo()
    if repo.grants_for(artifact_id) or repo.user_grants_for(artifact_id):
        return True
    return any(g.get("resource_id") == artifact_id for g in resource_grants_repo().list_all(resource_type="artifact"))


def agent_message_needs_ok(session_id: str, arguments: dict | None) -> bool:
    if not isinstance(arguments, dict) or not isinstance(arguments.get("to"), str):
        return True
    from src.agent_messages.service import needs_owner_ok

    return needs_owner_ok(session_id, arguments["to"])


def agent_handoff_apps(
    tool: str | None, arguments: dict | None, user: Any, source_agent_id: str | None, app_slug: str | None
) -> list[str]:
    if tool != AGENT_HANDOFF_TOOL or not isinstance(arguments, dict) or not isinstance(user, dict):
        return []
    target_ref = arguments.get("slug")
    if not source_agent_id or not app_slug or not isinstance(target_ref, str) or not target_ref.strip():
        return []
    try:
        from src.data_apps import views_service
        from src.repositories import agents_repo

        target = agents_repo().get_runnable_by_slug(str(user["id"]), target_ref.strip())
        if not target or target.get("deleted_at") is not None:
            return []
        return views_service.handoff_apps_for(user, source_agent_id, str(target["id"]), app_slug)
    except Exception:
        logger.debug("agent handoff policy lookup failed; keeping the approval card", exc_info=True)
        return []


__all__ = [
    "AGENT_HANDOFF_TOOL",
    "AGENT_MESSAGE_TOOL",
    "agent_message_needs_ok",
    "PROMPT_FREE_TOOLS",
    "SETTINGS_TOOL",
    "keeps_settings",
    "agent_handoff_apps",
    "autopilot_remember",
    "skips_prompt",
    "skips_working_copy_edit",
]
