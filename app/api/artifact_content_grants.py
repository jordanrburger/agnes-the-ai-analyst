from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel

from app.api.artifacts import _actor, _require_knowledge_spaces, _require_read, _service, _translate
from app.artifacts.access import require_artifacts_enabled
from app.auth.dependencies import require_person_credential
from src.artifacts.content_access import ArtifactContentAccess
from src.artifacts.errors import ArtifactError

router = APIRouter(
    prefix="/api/artifacts",
    tags=["artifacts"],
    dependencies=[
        Depends(require_artifacts_enabled),
        Depends(require_person_credential),
        Depends(_require_knowledge_spaces),
    ],
)


class AgentContentGrant(BaseModel):
    artifact_id: str
    agent_id: str
    granted_by: str
    created_at: datetime


class AgentContentGrants(BaseModel):
    data: list[AgentContentGrant]


@router.get("/{artifact_id}/agent-content-grants", response_model=AgentContentGrants)
def list_grants(artifact_id: str, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> dict:
    user, _, level = ctx
    try:
        return {
            "data": ArtifactContentAccess(svc).list_grants(actor=_actor(user, level=level), artifact_id=artifact_id)
        }
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.put("/{artifact_id}/agent-content-grants/{agent_id}", status_code=204)
def grant_content_access(
    artifact_id: str, agent_id: str, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)
) -> Response:
    user, _, level = ctx
    try:
        ArtifactContentAccess(svc).grant(actor=_actor(user, level=level), artifact_id=artifact_id, agent_id=agent_id)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    return Response(status_code=204)


@router.delete("/{artifact_id}/agent-content-grants/{agent_id}", status_code=204)
def revoke_content_access(
    artifact_id: str, agent_id: str, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)
) -> Response:
    user, _, level = ctx
    try:
        ArtifactContentAccess(svc).revoke(actor=_actor(user, level=level), artifact_id=artifact_id, agent_id=agent_id)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    return Response(status_code=204)
