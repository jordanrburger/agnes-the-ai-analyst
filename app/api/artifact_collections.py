from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field

from app.api.artifacts import _require_knowledge_spaces, _translate
from app.artifacts.access import require_artifact_level, require_artifacts_enabled
from src.artifacts import collections
from src.artifacts.errors import ArtifactError

router = APIRouter(
    prefix="/api/artifacts",
    tags=["artifacts"],
    dependencies=[Depends(require_artifacts_enabled), Depends(_require_knowledge_spaces)],
)
_require_read = require_artifact_level("read")
_require_manage = require_artifact_level("manage")


class CollectionSettings(BaseModel):
    enabled: bool


class CollectionMemberInput(BaseModel):
    position: int | None = Field(default=None, ge=0)


class CollectionItem(BaseModel):
    id: str
    title: str
    share_id: str | None = None
    status: str | None = None
    position: int | None = None


class CollectionItems(BaseModel):
    data: list[CollectionItem]
    partial: bool = False


@router.put("/{artifact_id}/collection", status_code=204)
def set_collection(artifact_id: str, body: CollectionSettings, user: Any = Depends(_require_manage)) -> Response:
    try:
        svc = collections.service()
        if body.enabled:
            svc.enable(user=user[0], artifact_id=artifact_id)
        else:
            svc.disable(user=user[0], artifact_id=artifact_id)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    return Response(status_code=204)


@router.get("/{artifact_id}/collection-members", response_model=CollectionItems)
def list_collection_members(artifact_id: str, user: Any = Depends(_require_read)) -> dict:
    try:
        rows, partial = collections.service().list_members(user=user[0], artifact_id=artifact_id)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    return {"data": rows, "partial": partial}


@router.put("/{artifact_id}/collection-members/{member_id}", status_code=204)
def put_collection_member(
    artifact_id: str,
    member_id: str,
    body: CollectionMemberInput,
    user: Any = Depends(_require_manage),
) -> Response:
    try:
        collections.service().put_member(
            user=user[0], artifact_id=artifact_id, member_artifact_id=member_id, position=body.position
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    return Response(status_code=204)


@router.delete("/{artifact_id}/collection-members/{member_id}", status_code=204)
def remove_collection_member(artifact_id: str, member_id: str, user: Any = Depends(_require_manage)) -> Response:
    try:
        collections.service().remove_member(user=user[0], artifact_id=artifact_id, member_artifact_id=member_id)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    return Response(status_code=204)


@router.get("/{artifact_id}/collections", response_model=CollectionItems)
def list_artifact_collections(artifact_id: str, user: Any = Depends(_require_read)) -> dict:
    try:
        rows, partial = collections.service().list_collections(user=user[0], artifact_id=artifact_id)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    return {"data": rows, "partial": partial}
