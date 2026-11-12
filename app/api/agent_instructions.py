from __future__ import annotations

from typing import Annotated, Any

import duckdb
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.api.agents_admin import _load_agent
from app.artifacts.access import at_least, effective_level, ensure_artifacts_enabled
from app.auth.access import require_agent_profiles_enabled, require_voice_calls_enabled
from app.auth.dependencies import _get_db, require_session_or_user_pat
from app.auth.elevation import admin_reach
from app.auth.super_admin import admin_reaches_item
from src.repositories import agent_prompt_bindings_repo, artifacts_repo
from src.voice.instructions import (
    MAX_INSTRUCTION_CHARS,
    InstructionsUnavailable,
    check_bindable,
    instruction_artifact_status,
)

router = APIRouter(
    prefix="/api/v1/agents",
    tags=["agents"],
    dependencies=[Depends(require_agent_profiles_enabled), Depends(require_voice_calls_enabled)],
)


class InstructionEditor(BaseModel):
    """A person or group who can change the agent's behaviour by editing its instruction artifact."""

    kind: str
    id: str
    name: str


class InstructionArtifactResponse(BaseModel):
    """Where an agent's instructions come from, and who can change them."""

    agent_id: str
    source_mode: str
    artifact_id: str | None = None
    title: str | None = None
    editors: list[InstructionEditor] = []
    warning: str | None = None


class InstructionArtifactBody(BaseModel):
    artifact_id: str


def _err(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"error": code, "message": message})


def _manageable_agent(agent_id: str, user: dict, conn: Any) -> tuple[dict, dict]:
    admin = admin_reach(user["id"], conn)
    row = _load_agent(agent_id, user, conn, require_owner=not admin)
    if not admin_reaches_item(row["owner_user_id"], user["id"], conn) and row["owner_user_id"] != user["id"]:
        raise _err(404, "agent_not_found", "Agent not found")
    return row, {**user, "is_admin": admin}


def _response(row: dict, viewer: dict) -> InstructionArtifactResponse:
    status = instruction_artifact_status(row, viewer)
    return InstructionArtifactResponse(agent_id=str(row["id"]), **status)


def _refuse_git_bound(agent_id: str) -> None:
    if agent_prompt_bindings_repo().get(agent_id).get("source_mode") == "git":
        raise _err(
            409,
            "prompt_bound_to_git",
            "This agent's prompt is bound to a template-repo file; an admin must unbind it first.",
        )


@router.get("/{agent_id}/instruction-artifact", response_model=InstructionArtifactResponse)
async def get_instruction_artifact(
    agent_id: str,
    user: Annotated[dict, Depends(require_session_or_user_pat())],
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> InstructionArtifactResponse:
    """The artifact an agent takes its instructions from, its Editors, and a warning when it cannot be read."""
    row, viewer = _manageable_agent(agent_id, user, conn)
    return _response(row, viewer)


@router.put("/{agent_id}/instruction-artifact", response_model=InstructionArtifactResponse)
async def put_instruction_artifact(
    agent_id: str,
    body: InstructionArtifactBody,
    user: Annotated[dict, Depends(require_session_or_user_pat())],
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> InstructionArtifactResponse:
    """Make the agent follow an artifact's current version as its instructions, in chat and in calls."""
    row, viewer = _manageable_agent(agent_id, user, conn)
    ensure_artifacts_enabled()
    _refuse_git_bound(agent_id)
    artifact = artifacts_repo().get(body.artifact_id)
    if (
        artifact is None
        or artifact.get("status") == "trashed"
        or not at_least(effective_level(viewer, artifact), "read")
    ):
        raise _err(404, "artifact_not_found", "No such artifact.")
    try:
        check_bindable(row, artifact)
    except InstructionsUnavailable as exc:
        if exc.code == "instructions_too_long":
            raise _err(
                422,
                "instructions_too_long",
                f"The artifact is longer than {MAX_INSTRUCTION_CHARS} characters; shorten it first.",
            ) from exc
        if exc.owner_denied:
            raise _err(
                422,
                "instruction_artifact_owner_cannot_read",
                "The agent's owner cannot read the artifact; share it with them first.",
            ) from exc
        raise _err(
            422,
            "instruction_artifact_unreadable",
            "The artifact's published content could not be read right now; try again, and if it keeps failing, publish a new version.",
        ) from exc
    agent_prompt_bindings_repo().bind_artifact(agent_id, artifact_id=str(artifact["id"]), updated_by=user["id"])
    return _response(row, viewer)


@router.delete("/{agent_id}/instruction-artifact", status_code=204)
async def delete_instruction_artifact(
    agent_id: str,
    user: Annotated[dict, Depends(require_session_or_user_pat())],
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> None:
    """Stop taking instructions from an artifact; the agent goes back to its stored prompt."""
    _manageable_agent(agent_id, user, conn)
    _refuse_git_bound(agent_id)
    agent_prompt_bindings_repo().unbind(agent_id, updated_by=user["id"])
