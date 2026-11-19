from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

PROMPT_FREE_TOOLS = frozenset({"artifact_create", "artifact_update"})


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


def skips_working_copy_edit(arguments: dict | None, user: Any, bound_ref: str | None) -> bool:
    if not isinstance(arguments, dict) or arguments.get("to") != "working_copy" or not bound_ref:
        return False
    try:
        from app.artifacts import access
        from src.artifacts import html_working_copies
        from src.artifacts.refs import ArtifactRefError, parse_artifact_ref

        if not html_working_copies.enabled():
            return False
        ref = arguments.get("artifact_id")
        if not isinstance(ref, str) or not ref.strip():
            return False
        _kind, token = parse_artifact_ref(ref)
        _bound_kind, bound_token = parse_artifact_ref(bound_ref)
        artifact = access.resolve_agent_artifact(token)
        bound = access.resolve_agent_artifact(bound_token)
        if not artifact or not bound or artifact.get("id") != bound.get("id"):
            return False
        if artifact.get("status") == "trashed":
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
    from src.artifacts.refs import ArtifactRefError, parse_artifact_ref

    ref = arguments.get("artifact_id")
    if not isinstance(ref, str) or not ref.strip():
        return False
    try:
        _kind, token = parse_artifact_ref(ref)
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


__all__ = ["PROMPT_FREE_TOOLS", "skips_prompt", "skips_working_copy_edit"]
