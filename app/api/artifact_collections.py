from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Response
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
    group_label: str | None = None
    url: str | None = None
    can_edit: bool = Field(
        default=False,
        description="True when the viewer may open this artifact in the web editor: Editor level, editor switched on, not frozen.",
    )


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


class CollectionCurationMember(BaseModel):
    id: str = Field(min_length=1, max_length=200)
    group_label: str | None = Field(default=None, max_length=200)


class CollectionCurationInput(BaseModel):
    map_initially_open: bool | None = None
    navigation_enabled: bool | None = None
    base_revision: int = Field(ge=0)
    base_incarnation: str = Field(min_length=1, max_length=50)
    home_mode: Literal["authored", "index"]
    index_layout: Literal["cards", "compact", "list"]
    members: list[CollectionCurationMember] = Field(max_length=1000)


class CollectionCuration(BaseModel):
    map_enabled: bool = False
    map_initially_open: bool = False
    navigation_enabled: bool = True
    home_mode: Literal["authored", "index"]
    index_layout: Literal["cards", "compact", "list"]
    revision: int
    incarnation: str
    members: list[CollectionCurationMember]
    partial: bool


class CollectionIndexItem(BaseModel):
    id: str
    title: str
    url: str | None = None
    summary: str | None = None
    cover_url: str | None = None
    group_label: str | None = None


class CollectionIndexGroup(BaseModel):
    label: str | None
    items: list[CollectionIndexItem]


class CollectionIndex(BaseModel):
    navigation_enabled: bool = True
    artifact_id: str
    title: str
    home_mode: Literal["authored", "index"]
    index_layout: Literal["cards", "compact", "list"]
    revision: int
    groups: list[CollectionIndexGroup]
    partial: bool
    next_offset: int | None
    markdown: str | None = None


class CollectionMapRoot(BaseModel):
    id: str
    artifact_id: str
    share_id: str
    title: str
    url: str
    settings_url: str | None = None


class CollectionMapNode(CollectionMapRoot):
    parent_id: str | None = None
    page_id: str | None = None
    kind: Literal["collection", "artifact", "page"]
    role: Literal["Reader", "Commenter", "Editor", "Owner"] | None = None
    locked: bool
    access_reason: str | None = None
    access_url: str | None = None
    action_label: str | None = None
    request_access_url: str | None = None
    current: bool
    ancestor: bool
    cycle: bool
    group_label: str | None = None
    position: int
    has_more: bool
    explore_url: str | None = None
    path: list[str]


class CollectionMapEdge(BaseModel):
    id: str
    source: str
    target: str
    kind: Literal["membership", "page", "reference", "related"]


class CollectionMapResponse(BaseModel):
    root: CollectionMapRoot
    current_id: str
    current_url: str
    initially_open: bool
    nodes: list[CollectionMapNode]
    edges: list[CollectionMapEdge]
    focus_path: list[str]
    offset: int
    limit: int
    has_more: bool
    previous_url: str | None = None
    next_url: str | None = None
    map_url: str
    partial: bool
    source: Literal["server"] = "server"


@router.get("/{artifact_id}/collection-map", response_model=CollectionMapResponse)
def collection_map(
    artifact_id: str,
    focus_path: str = Query(default="", max_length=1031),
    current_path: str = Query(default="", max_length=1031),
    current_page_id: str | None = Query(default=None, max_length=128),
    current_version: int | None = Query(default=None, ge=1),
    offset: int = Query(default=0, ge=0, le=100000),
    limit: int = Query(default=50, ge=1, le=100),
    include_links: bool = False,
    user: Any = Depends(_require_read),
) -> dict:
    from src.artifacts.collection_map import parse_path

    try:
        return collections.service().map(
            user=user[0],
            artifact_id=artifact_id,
            focus_path=parse_path(focus_path),
            current_path=parse_path(current_path),
            current_page_id=current_page_id,
            current_version=current_version,
            offset=offset,
            limit=limit,
            include_links=include_links,
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.get("/{artifact_id}/collection-curation", response_model=CollectionCuration)
def get_collection_curation(artifact_id: str, user: Any = Depends(_require_read)) -> dict:
    try:
        return collections.service().curation(user=user[0], artifact_id=artifact_id)
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.put("/{artifact_id}/collection-curation", response_model=CollectionCuration)
def curate_collection(
    artifact_id: str,
    body: CollectionCurationInput,
    user: Any = Depends(_require_manage),
) -> dict:
    try:
        return collections.service().curate(user=user[0], artifact_id=artifact_id, **body.model_dump())
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.get("/{artifact_id}/collection-index", response_model=CollectionIndex)
def collection_index(
    artifact_id: str,
    representation: Literal["json", "markdown"] = "json",
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100000),
    q: str = Query(default="", max_length=200),
    user: Any = Depends(_require_read),
) -> dict:
    from src.artifacts.collection_index import index_markdown

    try:
        projection = collections.service().index(user=user[0], artifact_id=artifact_id, limit=limit, offset=offset, q=q)
        if representation == "markdown":
            projection["markdown"] = index_markdown(projection)
        return projection
    except ArtifactError as exc:
        raise _translate(exc) from exc
