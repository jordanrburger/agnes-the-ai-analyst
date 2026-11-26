from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field

from app.api.artifacts import _actor, _require_knowledge_spaces, _require_read, _service, _translate
from app.api.artifacts_models import ArtifactPageLink
from app.artifacts.access import require_artifacts_enabled
from app.cursor import MAX_OFFSET
from src.artifacts.embeds import publish_notices
from src.artifacts.errors import ArtifactError
from src.brain_pages.access import require_version_shown

router = APIRouter(
    prefix="/api/artifacts",
    tags=["artifacts"],
    dependencies=[Depends(require_artifacts_enabled), Depends(_require_knowledge_spaces)],
)


class PageItem(BaseModel):
    reader_url: str | None = None
    source_type: Literal["markdown", "html", "sheet"] = "markdown"
    id: str
    canonical_id: str | None = None
    kind: Literal["home", "page"] | None = None
    artifact_id: str
    title: str
    head_version: int | None = None
    head_pinned: bool | None = None
    published_version: int | None = None
    latest_version: int | None = None
    position: int = 0
    parent_page_id: str | None = None
    trashed_at: datetime | None = None
    original_created_at: datetime | None = None
    original_updated_at: datetime | None = None
    last_edited_at: datetime | None = None
    effective_created_at: datetime | None = None
    effective_updated_at: datetime | None = None
    summary: str | None = None
    keywords: list[str] = Field(default_factory=list)
    summary_source: str | None = None
    properties: dict[str, Any] = Field(default_factory=dict)


class PageList(BaseModel):
    data: list[PageItem]


class PageCreate(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    markdown: str | None = Field(default=None, min_length=1)
    html: str | None = Field(default=None, min_length=1)
    markdown_source: str | None = Field(default=None, min_length=1)
    summary: str | None = Field(default=None, max_length=4000)
    keywords: list[str] | None = Field(default=None, max_length=200)
    properties: dict[str, Any] | None = None
    parent_page_id: str | None = Field(default=None, max_length=100)
    page_id: str | None = Field(default=None, max_length=100)


class PageIdReserve(BaseModel):
    count: int = Field(default=1, ge=1, le=100)


class ReservedPageIds(BaseModel):
    page_ids: list[str]


class PageMove(BaseModel):
    parent_page_id: str | None = Field(max_length=100)
    position: int | None = Field(default=None, ge=0, le=100000)


class PagePublish(BaseModel):
    markdown: str | None = Field(default=None, min_length=1)
    html: str | None = Field(default=None, min_length=1)
    markdown_source: str | None = Field(default=None, min_length=1)
    base_version: int = Field(ge=1)
    title: str | None = Field(default=None, min_length=1, max_length=500)
    note: str | None = None
    summary: str | None = Field(default=None, max_length=4000)
    keywords: list[str] | None = Field(default=None, max_length=200)
    properties: dict[str, Any] | None = None


class PagePublished(PageItem):
    notices: list[dict[str, str]] = Field(default_factory=list)


class PageContent(BaseModel):
    source_type: Literal["markdown", "html", "sheet"] = "markdown"
    reader_url: str | None = None
    artifact_id: str
    page_id: str
    canonical_id: str | None = None
    kind: Literal["home", "page"] | None = None
    title: str
    version: int
    representation: str
    sha256: str
    total_chars: int
    offset: int
    truncated: bool
    next_offset: int | None = None
    content: str
    properties: dict[str, Any] = Field(default_factory=dict)
    links: list[ArtifactPageLink] | None = None
    links_omitted: Literal["too_large"] | None = None
    html_available: bool | None = None


def _pages(svc: Any = Depends(_service)) -> Any:
    from src.artifacts.pages import ArtifactPagesService

    return ArtifactPagesService(svc)


@router.get("/{artifact_id}/pages", response_model=PageList)
def list_pages(
    artifact_id: str,
    include_trashed: bool = False,
    user: Any = Depends(_require_read),
    svc: Any = Depends(_pages),
) -> dict:
    try:
        return {
            "data": svc.list(
                actor=_actor(user[0], level=user[2]), artifact_id=artifact_id, include_trashed=include_trashed
            )
        }
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.post("/{artifact_id}/pages", status_code=201, response_model=PagePublished)
def create_page(
    artifact_id: str, body: PageCreate, user: Any = Depends(_require_read), svc: Any = Depends(_pages)
) -> dict:
    try:
        created = svc.create(actor=_actor(user[0], level=user[2]), artifact_id=artifact_id, **body.model_dump())
        return {**created, "notices": publish_notices(created, user[1])}
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.post("/{artifact_id}/pages/reserved-ids", response_model=ReservedPageIds)
def reserve_page_ids(
    artifact_id: str, body: PageIdReserve, user: Any = Depends(_require_read), svc: Any = Depends(_pages)
) -> dict:
    try:
        return {
            "page_ids": svc.reserve_ids(actor=_actor(user[0], level=user[2]), artifact_id=artifact_id, count=body.count)
        }
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.get("/{artifact_id}/pages/{page_id}", response_model=PageItem)
def get_page(artifact_id: str, page_id: str, user: Any = Depends(_require_read), svc: Any = Depends(_pages)) -> dict:
    try:
        return svc.get(actor=_actor(user[0], level=user[2]), artifact_id=artifact_id, page_id=page_id)
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.get("/{artifact_id}/pages/{page_id}/content", response_model=PageContent)
def read_page(
    artifact_id: str,
    page_id: str,
    version: int | None = Query(default=None, ge=1),
    representation: Literal["source_markdown", "source_html"] = "source_markdown",
    offset: int = Query(default=0, ge=0, le=MAX_OFFSET),
    limit: int = Query(default=40000, ge=1, le=200000),
    user: Any = Depends(_require_read),
    svc: Any = Depends(_pages),
) -> dict:
    try:
        require_version_shown(user[0], user[1], version)
        return svc.read(
            actor=_actor(user[0], level=user[2]),
            artifact_id=artifact_id,
            page_id=page_id,
            version=version,
            offset=offset,
            limit=limit,
            representation=representation,
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.post("/{artifact_id}/pages/{page_id}/versions", status_code=201, response_model=PagePublished)
def publish_page(
    artifact_id: str,
    page_id: str,
    body: PagePublish,
    user: Any = Depends(_require_read),
    svc: Any = Depends(_pages),
) -> dict:
    try:
        published = svc.publish(
            actor=_actor(user[0], level=user[2]), artifact_id=artifact_id, page_id=page_id, **body.model_dump()
        )
        item = svc.get(actor=_actor(user[0], level=user[2]), artifact_id=artifact_id, page_id=page_id)
        return {
            **item,
            "published_version": published.get("number"),
            "notices": publish_notices(published, user[1]),
        }
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.delete("/{artifact_id}/pages/{page_id}", status_code=204)
def trash_page(
    artifact_id: str, page_id: str, user: Any = Depends(_require_read), svc: Any = Depends(_pages)
) -> Response:
    try:
        svc.trash(actor=_actor(user[0], level=user[2]), artifact_id=artifact_id, page_id=page_id)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    return Response(status_code=204)


@router.post("/{artifact_id}/pages/{page_id}/move", response_model=PageItem)
def move_page(
    artifact_id: str, page_id: str, body: PageMove, user: Any = Depends(_require_read), svc: Any = Depends(_pages)
) -> dict:
    try:
        return svc.move(
            actor=_actor(user[0], level=user[2]),
            artifact_id=artifact_id,
            page_id=page_id,
            parent_page_id=body.parent_page_id,
            position=body.position,
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.post("/{artifact_id}/pages/{page_id}/restore", status_code=204)
def restore_page(
    artifact_id: str, page_id: str, user: Any = Depends(_require_read), svc: Any = Depends(_pages)
) -> Response:
    try:
        svc.restore(actor=_actor(user[0], level=user[2]), artifact_id=artifact_id, page_id=page_id)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    return Response(status_code=204)


class PageVersion(BaseModel):
    reader_url: str | None = None
    source_type: Literal["markdown", "html", "sheet"] = "markdown"
    number: int
    title: str
    note: str | None = None
    author_user_id: str | None = None
    author_agent_id: str | None = None
    finalized_at: datetime | None = None
    imported_author_name: str | None = None
    imported_created_at: datetime | None = None
    imported_original_id: str | None = None
    summary: str | None = None
    keywords: list[str] = Field(default_factory=list)
    summary_source: str | None = None
    properties: dict[str, Any] = Field(default_factory=dict)


class PageVersions(BaseModel):
    data: list[PageVersion]


@router.get("/{artifact_id}/pages/{page_id}/versions", response_model=PageVersions)
def list_page_versions(
    artifact_id: str, page_id: str, user: Any = Depends(_require_read), svc: Any = Depends(_pages)
) -> dict:
    try:
        return {"data": svc.versions(actor=_actor(user[0], level=user[2]), artifact_id=artifact_id, page_id=page_id)}
    except ArtifactError as exc:
        raise _translate(exc) from exc


class OutgoingLink(BaseModel):
    target: str
    state: Literal["live", "trashed", "unresolved"]
    page_id: str | None = None
    canonical_id: str | None = None
    kind: Literal["home", "page"] | None = None
    title: str | None = None
    reader_url: str | None = None


class Backlink(BaseModel):
    page_id: str
    canonical_id: str
    kind: Literal["home", "page"]
    title: str
    revision: int
    reader_url: str | None = None


class PageLinks(BaseModel):
    artifact_id: str
    page_id: str
    canonical_id: str
    kind: Literal["home", "page"]
    revision: int | None = None
    complete: bool
    indexing: bool
    truncated: bool
    truncation: Literal["links", "budget"] | None = None
    outgoing: list[OutgoingLink]
    backlinks: list[Backlink]


@router.get("/{artifact_id}/pages/{page_id}/links", response_model=PageLinks)
def page_links(artifact_id: str, page_id: str, user: Any = Depends(_require_read), svc: Any = Depends(_pages)) -> dict:
    try:
        return svc.links(actor=_actor(user[0], level=user[2]), artifact_id=artifact_id, page_id=page_id)
    except ArtifactError as exc:
        raise _translate(exc) from exc


class SectionEntry(BaseModel):
    id: str
    ordinal: int
    level: int
    heading: str
    parent_id: str | None = None
    start: int
    end: int
    size: int
    sha256: str
    content_sha256: str


class SectionFrame(BaseModel):
    artifact_id: str
    page_id: str
    canonical_id: str
    kind: Literal["home", "page"]
    version: int
    head_version: int | None = None
    head_pinned: bool
    status: Literal["ok", "no_source", "too_many"]
    source_sha256: str | None = None
    parser_version: int
    source_kind: Literal["markdown", "html_companion", "composed_reading"] | None = None


class PageOutline(SectionFrame):
    section_count: int
    sections: list[SectionEntry]


class SectionContent(SectionFrame):
    section: SectionEntry
    total_chars: int
    offset: int
    truncated: bool
    next_offset: int | None = None
    content: str


class SectionReplace(BaseModel):
    expected_sha256: str = Field(min_length=64, max_length=64)
    markdown: str = Field(min_length=1)
    base_version: int = Field(ge=1)
    idempotency_key: str = Field(min_length=1, max_length=200)
    note: str | None = None
    title: str | None = Field(default=None, min_length=1, max_length=500)
    summary: str | None = Field(default=None, max_length=4000)
    keywords: list[str] | None = Field(default=None, max_length=200)


class SectionReplaced(BaseModel):
    artifact_id: str
    page_id: str
    canonical_id: str
    kind: Literal["home", "page"]
    revision: int
    published_version: int
    title: str
    head_version: int | None = None
    head_pinned: bool
    replayed: bool
    source_sha256: str | None = None
    section: SectionEntry | None = None


class MediaConvert(BaseModel):
    base_version: int = Field(ge=1)
    idempotency_key: str = Field(min_length=1, max_length=200)
    note: str | None = None


class MediaConverted(BaseModel):
    artifact_id: str
    page_id: str
    canonical_id: str
    kind: Literal["home", "page"]
    published_version: int | None = None
    converted: int
    uploaded: int
    skipped: dict[str, int]
    inline_bytes_removed: int
    head_version: int | None = None
    head_pinned: bool
    replayed: bool


def _sections(svc: Any = Depends(_pages)) -> Any:
    from src.artifacts.section_edit import SectionEditor

    return SectionEditor(svc)


@router.get("/{artifact_id}/pages/{page_id}/outline", response_model=PageOutline)
def page_outline(
    artifact_id: str,
    page_id: str,
    version: int | None = Query(default=None, ge=1),
    user: Any = Depends(_require_read),
    editor: Any = Depends(_sections),
) -> dict:
    try:
        require_version_shown(user[0], user[1], version)
        return editor.outline(
            actor=_actor(user[0], level=user[2]), artifact_id=artifact_id, page_id=page_id, version=version
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.get("/{artifact_id}/pages/{page_id}/sections/{section_id}", response_model=SectionContent)
def read_section(
    artifact_id: str,
    page_id: str,
    section_id: str,
    version: int | None = Query(default=None, ge=1),
    offset: int = Query(default=0, ge=0, le=MAX_OFFSET),
    limit: int = Query(default=40000, ge=1, le=200000),
    user: Any = Depends(_require_read),
    editor: Any = Depends(_sections),
) -> dict:
    try:
        require_version_shown(user[0], user[1], version)
        return editor.read(
            actor=_actor(user[0], level=user[2]),
            artifact_id=artifact_id,
            page_id=page_id,
            section_id=section_id,
            version=version,
            offset=offset,
            limit=limit,
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.put("/{artifact_id}/pages/{page_id}/sections/{section_id}", response_model=SectionReplaced)
def replace_section(
    artifact_id: str,
    page_id: str,
    section_id: str,
    body: SectionReplace,
    user: Any = Depends(_require_read),
    editor: Any = Depends(_sections),
) -> dict:
    from src.artifacts.section_edit import OMITTED

    optional = {
        name: getattr(body, name)
        for name in ("title", "summary", "keywords")
        if name in body.model_fields_set and (getattr(body, name) is not None or name == "summary")
    }
    try:
        return editor.replace(
            actor=_actor(user[0], level=user[2]),
            artifact_id=artifact_id,
            page_id=page_id,
            section_id=section_id,
            expected_sha256=body.expected_sha256,
            markdown=body.markdown,
            base_version=body.base_version,
            idempotency_key=body.idempotency_key,
            note=body.note,
            title=optional.get("title", OMITTED),
            summary=optional.get("summary", OMITTED),
            keywords=optional.get("keywords", OMITTED),
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.post("/{artifact_id}/pages/{page_id}/convert-media", response_model=MediaConverted)
def convert_media(
    artifact_id: str,
    page_id: str,
    body: MediaConvert,
    user: Any = Depends(_require_read),
    svc: Any = Depends(_pages),
) -> dict:
    """Move the inline base64 images and media of one page into stored assets and publish one new revision.

    Editor access or an agent content grant. `base_version` must be the newest revision of the page
    (`409 base_not_head` otherwise). Only PNG, JPEG, GIF and WebP images, MP4 and WebM video and MP3 and Ogg
    audio in `img`, `video`, `audio` and `source` attributes and Markdown images are converted; everything
    else stays inline and is counted in `skipped`. The conversion is all or nothing: a page with more than
    `artifacts.limits.max_media_conversions_per_call` media, or whose result would pass the asset limits, is
    refused before anything is uploaded. Nothing to convert answers `200` with `published_version: null`.
    Retrying the same `idempotency_key` returns the original counts. Answers `404
    artifact_knowledge_spaces_disabled` while the `artifact_knowledge_spaces` switch is off.
    """
    from src.artifacts.media_conversion import MediaConverter

    try:
        return MediaConverter(svc).convert(
            actor=_actor(user[0], level=user[2]),
            artifact_id=artifact_id,
            page_id=page_id,
            base_version=body.base_version,
            idempotency_key=body.idempotency_key,
            note=body.note,
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
