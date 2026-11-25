from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field

from app.api.artifacts import _require_knowledge_spaces, _translate
from app.api.artifacts_models import ArtifactThumb
from app.artifacts.access import require_artifact_level, require_artifacts_enabled
from src.artifacts import spaces
from src.artifacts.errors import ArtifactError

router = APIRouter(
    prefix="/api/artifacts",
    tags=["artifacts"],
    dependencies=[Depends(require_artifacts_enabled), Depends(_require_knowledge_spaces)],
)
_require_read = require_artifact_level("read")
_require_manage = require_artifact_level("manage")


class SpaceSettings(BaseModel):
    enabled: bool


class SpaceMemberInput(BaseModel):
    position: int | None = Field(default=None, ge=0)
    group_label: str | None = Field(
        default=None,
        max_length=200,
        description="Group label in a curated space index. Omitted or empty keeps the current label; Undo of a removal sends the old one back.",
    )


class SpaceItem(BaseModel):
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
    navigation_enabled: bool | None = Field(
        default=None,
        description="GET /spaces only: the Space shows its navigation to readers. Absent elsewhere.",
    )


class SpaceItems(BaseModel):
    data: list[SpaceItem]
    partial: bool = False
    locked_count: int = Field(
        default=0,
        description="How many more are there that the viewer can't open. They are left out of data; trashed ones are not counted.",
    )


@router.put("/{artifact_id}/space", status_code=204)
def set_space(artifact_id: str, body: SpaceSettings, user: Any = Depends(_require_manage)) -> Response:
    try:
        svc = spaces.service()
        if body.enabled:
            svc.enable(user=user[0], artifact_id=artifact_id)
        else:
            svc.disable(user=user[0], artifact_id=artifact_id)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    return Response(status_code=204)


@router.get("/{artifact_id}/space-members", response_model=SpaceItems)
def list_space_members(artifact_id: str, user: Any = Depends(_require_read)) -> dict:
    try:
        rows, partial, locked = spaces.service().list_members(user=user[0], artifact_id=artifact_id)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    return {"data": rows, "partial": partial, "locked_count": locked}


@router.put("/{artifact_id}/space-members/{member_id}", status_code=204)
def put_space_member(
    artifact_id: str,
    member_id: str,
    body: SpaceMemberInput,
    user: Any = Depends(_require_manage),
) -> Response:
    try:
        spaces.service().put_member(
            user=user[0],
            artifact_id=artifact_id,
            member_artifact_id=member_id,
            position=body.position,
            group_label=body.group_label,
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    return Response(status_code=204)


@router.delete("/{artifact_id}/space-members/{member_id}", status_code=204)
def remove_space_member(artifact_id: str, member_id: str, user: Any = Depends(_require_manage)) -> Response:
    try:
        spaces.service().remove_member(user=user[0], artifact_id=artifact_id, member_artifact_id=member_id)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    return Response(status_code=204)


@router.get("/{artifact_id}/spaces", response_model=SpaceItems)
def list_artifact_spaces(artifact_id: str, user: Any = Depends(_require_read)) -> dict:
    try:
        svc = spaces.service()
        rows, partial, locked = svc.list_spaces(user=user[0], artifact_id=artifact_id)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    for row in rows:
        space = svc.repo.get(row["id"])
        row["navigation_enabled"] = bool(space["navigation_enabled"]) if space else True
    return {"data": rows, "partial": partial, "locked_count": locked}


class SpaceCurationMember(BaseModel):
    id: str = Field(min_length=1, max_length=200)
    group_label: str | None = Field(default=None, max_length=200)


class SpaceCurationInput(BaseModel):
    map_initially_open: bool | None = None
    navigation_enabled: bool | None = None
    base_revision: int = Field(ge=0)
    base_incarnation: str = Field(min_length=1, max_length=50)
    home_mode: Literal["authored", "index"]
    index_layout: Literal["cards", "compact", "list"]
    members: list[SpaceCurationMember] = Field(max_length=1000)


class SpaceCuration(BaseModel):
    map_enabled: bool = False
    map_initially_open: bool = False
    navigation_enabled: bool = True
    home_mode: Literal["authored", "index"]
    index_layout: Literal["cards", "compact", "list"]
    revision: int
    incarnation: str
    members: list[SpaceCurationMember]
    partial: bool


class SpaceIndexItem(BaseModel):
    id: str
    title: str
    url: str | None = None
    summary: str | None = None
    cover_url: str | None = None
    cover_source: Literal["author", "extracted", "rendered", "generated"] | None = None
    thumb: ArtifactThumb | None = None
    updated_at: datetime | None = None
    group_label: str | None = None
    locked: bool = False
    request_access_url: str | None = None


class SpaceIndexGroup(BaseModel):
    label: str | None
    items: list[SpaceIndexItem]


class SpaceIndex(BaseModel):
    navigation_enabled: bool = True
    artifact_id: str
    title: str
    home_mode: Literal["authored", "index"]
    index_layout: Literal["cards", "compact", "list"]
    revision: int
    groups: list[SpaceIndexGroup]
    partial: bool
    next_offset: int | None
    markdown: str | None = None


class SpaceMapRoot(BaseModel):
    id: str
    artifact_id: str
    share_id: str
    title: str
    url: str
    settings_url: str | None = None


class SpaceMapNode(SpaceMapRoot):
    parent_id: str | None = None
    page_id: str | None = None
    kind: Literal["space", "artifact", "page"]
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


class SpaceMapEdge(BaseModel):
    id: str
    source: str
    target: str
    kind: Literal["membership", "page", "reference", "related"]


class SpaceMapResponse(BaseModel):
    root: SpaceMapRoot
    current_id: str
    current_url: str
    initially_open: bool
    nodes: list[SpaceMapNode]
    edges: list[SpaceMapEdge]
    focus_path: list[str]
    offset: int
    limit: int
    has_more: bool
    previous_url: str | None = None
    next_url: str | None = None
    map_url: str
    partial: bool
    source: Literal["server"] = "server"


@router.get("/{artifact_id}/space-map", response_model=SpaceMapResponse)
def space_map(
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
    from src.artifacts.space_map import offer_access_request, parse_path
    from src.repositories import artifacts_repo

    try:
        value = spaces.service().map(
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
    repo = artifacts_repo()
    for node in value["nodes"]:
        offer_access_request(node, user[0], repo)
    return value


@router.get("/{artifact_id}/space-curation", response_model=SpaceCuration)
def get_space_curation(artifact_id: str, user: Any = Depends(_require_read)) -> dict:
    try:
        return spaces.service().curation(user=user[0], artifact_id=artifact_id)
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.put("/{artifact_id}/space-curation", response_model=SpaceCuration)
def curate_space(
    artifact_id: str,
    body: SpaceCurationInput,
    user: Any = Depends(_require_manage),
) -> dict:
    try:
        return spaces.service().curate(user=user[0], artifact_id=artifact_id, **body.model_dump())
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.get("/{artifact_id}/space-index", response_model=SpaceIndex)
def space_index(
    artifact_id: str,
    representation: Literal["json", "markdown"] = "json",
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=100000),
    q: str = Query(default="", max_length=200),
    include_locked: bool = False,
    user: Any = Depends(_require_read),
) -> dict:
    from src.artifacts.space_index import index_markdown

    try:
        projection = spaces.service().index(
            user=user[0], artifact_id=artifact_id, limit=limit, offset=offset, q=q, include_locked=include_locked
        )
        if representation == "markdown":
            projection["markdown"] = index_markdown(projection)
        return projection
    except ArtifactError as exc:
        raise _translate(exc) from exc
