from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.artifacts import access as pub_access
from app.artifacts.access import human_id
from app.auth.dependencies import get_current_user
from src.artifacts.errors import ArtifactError
from src.artifacts.working_copies import OMITTED, WorkingCopies, working_copies
from src.audit_helpers import log_safe

router = APIRouter(
    prefix="/api/artifacts/working-copies",
    tags=["artifacts"],
    dependencies=[Depends(pub_access.require_artifacts_enabled)],
)


class WorkingCopyBlocked(BaseModel):
    code: str
    message: str


class DraftPage(BaseModel):
    id: str
    title: str
    position: int
    updated_at: datetime
    planned_page_id: str
    revision: int


class WorkingCopyOut(BaseModel):
    id: str
    artifact_id: str | None = None
    page_id: str | None = Field(
        default=None,
        description="The page of the artifact this draft edits; null is the home page.",
    )
    parent_working_copy_id: str | None = Field(
        default=None,
        description="The new document this draft page belongs to until the document is first published; null otherwise.",
    )
    planned_page_id: str | None = Field(
        default=None,
        description="The id this draft page will have as a page of the published artifact; set from the moment the draft page is created.",
    )
    position: int | None = Field(
        default=None, description="Where this draft page sits among its siblings (1 is first)."
    )
    title: str
    markdown: str
    mode: Literal["document", "slides"]
    revision: int
    base_version: int | None = None
    published_revision: int | None = None
    published_version: int | None = None
    parent_title: str | None = Field(
        default=None,
        description="The title of the new document this draft page belongs to; null when this is not a draft page.",
    )
    draft_pages: list[DraftPage] = Field(
        default_factory=list,
        description="The draft pages of a document that is not published yet, in order; a draft page lists its siblings, itself included. Empty when there are none.",
    )
    blocked: WorkingCopyBlocked | None = Field(
        default=None,
        description="Why this page draft cannot be saved, previewed, rebased or published right now (pages off, page in the bin, access lowered); null when it can, and always null for a home draft. Read-only: asking changes nothing.",
    )
    created_at: datetime
    updated_at: datetime


class WorkingCopySaved(BaseModel):
    id: str
    artifact_id: str | None = None
    page_id: str | None = Field(
        default=None,
        description="The page of the artifact this draft edits; null is the home page.",
    )
    parent_working_copy_id: str | None = Field(
        default=None,
        description="The new document this draft page belongs to until the document is first published; null otherwise.",
    )
    planned_page_id: str | None = Field(
        default=None,
        description="The id this draft page will have as a page of the published artifact; set from the moment the draft page is created.",
    )
    position: int | None = Field(
        default=None, description="Where this draft page sits among its siblings (1 is first)."
    )
    title: str
    mode: Literal["document", "slides"]
    revision: int
    base_version: int | None = None
    published_revision: int | None = None
    published_version: int | None = None
    created_at: datetime
    updated_at: datetime


class WorkingCopyCreated(WorkingCopyOut):
    pinned: bool = Field(
        default=False,
        description="True when the artifact's link serves a pinned version, so the text was taken from the newest live one.",
    )


class WorkingCopySummary(BaseModel):
    id: str
    kind: Literal["markdown", "html"] = Field(
        default="markdown",
        description="markdown: a draft opened in the editor. html: unpublished in-place changes to an HTML artifact, opened in the viewer and discarded with DELETE /api/artifacts/{artifact_id}/working-copy; listed first on the first page.",
    )
    artifact_id: str | None = None
    page_id: str | None = Field(
        default=None,
        description="The page of the artifact this draft edits; null is the home page.",
    )
    parent_working_copy_id: str | None = Field(
        default=None,
        description="The new document this draft page belongs to until the document is first published; null otherwise.",
    )
    planned_page_id: str | None = Field(
        default=None,
        description="The id this draft page will have as a page of the published artifact; set from the moment the draft page is created.",
    )
    position: int | None = Field(
        default=None, description="Where this draft page sits among its siblings (1 is first)."
    )
    title: str
    mode: Literal["document", "slides"]
    revision: int
    base_version: int | None = None
    published_revision: int | None = None
    published_version: int | None = None
    size_bytes: int
    artifact_title: str | None = Field(
        default=None,
        description="The title of the artifact the draft belongs to; null for an unpublished document or when access was lost.",
    )
    pending_pages: int = Field(default=0, description="How many draft pages of this document are not published yet.")
    pending_pages_updated_at: datetime | None = Field(
        default=None, description="When the newest draft page of this document was saved."
    )
    access_lost: bool = Field(
        default=False,
        description="True when the person can no longer open the artifact this copy was taken from; the entry carries no title or text and can only be deleted.",
    )
    created_at: datetime
    updated_at: datetime


class WorkingCopiesResponse(BaseModel):
    data: list[WorkingCopySummary]
    has_more: bool
    next_cursor: str | None = None


class WorkingCopyCreate(BaseModel):
    artifact_id: str | None = Field(
        default=None,
        max_length=200,
        description="Open this artifact's Markdown source for editing. Omitted: start a new document.",
    )
    page_id: str | None = Field(
        default=None,
        max_length=200,
        description="Edit this page of the artifact instead of its home page. Needs artifact_id. home or omitted: the home page.",
    )
    parent_working_copy_id: str | None = Field(
        default=None,
        max_length=200,
        description="Add a draft page to this new document, which is not published yet. Takes only title; the page starts as a heading with that title.",
    )
    title: str | None = Field(default=None, max_length=500)
    mode: Literal["document", "slides"] | None = None


class WorkingCopyUpdate(BaseModel):
    markdown: str
    title: str = Field(max_length=500)
    mode: Literal["document", "slides"] | None = Field(
        default=None,
        description="Ignored: the mode is derived from the Markdown front matter and returned.",
    )
    expected_revision: int = Field(ge=1)


class WorkingCopyRebase(BaseModel):
    to_version: int = Field(ge=1, description="Must be the artifact's newest live version.")
    expected_revision: int = Field(ge=1)
    markdown: str | None = Field(
        default=None,
        description="Replaces the working copy's text. Omitted: the text is kept as it is.",
    )
    title: str | None = Field(default=None, max_length=500)


class InitiatingPage(BaseModel):
    working_copy_id: str = Field(max_length=200)
    revision: int = Field(ge=1)


class WorkingCopyPublish(BaseModel):
    revision: int = Field(ge=1)
    initiating_page: InitiatingPage | None = Field(
        default=None,
        description="The draft page the person published from and the revision they see; 409 stale_revision if it was saved since.",
    )
    summary: str | None = Field(default=None, max_length=4000)
    keywords: list[str] | None = Field(default=None, max_length=200)
    snapshot_cover: Any = Field(
        default=None,
        description="Optional image data URL of the top of the document, captured by the editor. Any problem with it discards it; the publish still succeeds.",
    )


class PageError(BaseModel):
    code: str
    message: str


class WorkingCopyPageReceipt(BaseModel):
    artifact_id: str
    page_id: str | None = None
    version: int
    url: str | None = None
    share_id: str | None = None
    head_version: int | None = None
    pinned: bool


class PagePublishOutcome(BaseModel):
    working_copy_id: str
    outcome: Literal["published", "reconciled", "failed", "blocked"]
    receipt: WorkingCopyPageReceipt | None = None
    error: PageError | None = None
    unpublished_changes: bool = Field(
        description="True when the page has saved text that is not in its published version; the next publish of that page publishes it."
    )


class WorkingCopyPublished(BaseModel):
    status: Literal["complete", "partial"] = Field(
        default="complete",
        description="complete: the document and every draft page are live. partial: the document is live and some pages are not; see pages.",
    )
    home: WorkingCopyPageReceipt | None = None
    pages: list[PagePublishOutcome] = Field(default_factory=list)
    artifact_id: str
    page_id: str | None = Field(
        default=None, description="The page that was published; null when the home page (the artifact) was."
    )
    version: int
    url: str | None = None
    share_id: str | None = None
    head_version: int | None = None
    pinned: bool
    notices: list[dict[str, str]] = Field(
        default_factory=list,
        description="Things the author should know about this publish, such as an embedded Google file readers only see as a link (embeds_google_hidden).",
    )


class WorkingCopyPreview(BaseModel):
    revision: int = Field(ge=0)
    vs_revision: int | None = Field(
        default=None,
        ge=0,
        description="An earlier kept revision to highlight the changes against, with the removed words shown inline. HTML, composed and Markdown working copies; a Markdown copy keeps the revisions Agnes edited or restored.",
    )


class WorkingCopyPreviewCode(BaseModel):
    url: str
    expires_in: int


def _person(user: Any = Depends(get_current_user)) -> tuple[Any, str]:
    return user, pub_access.require_person(user)


def _wc() -> WorkingCopies:
    from src.repositories import artifacts_repo

    artifacts_repo()
    return working_copies()


def _run(call: Callable[[], Any]) -> Any:
    from src.artifacts.store import ArtifactsStoreUnavailable

    try:
        return call()
    except ArtifactError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.as_dict()) from exc
    except ArtifactsStoreUnavailable as exc:
        raise HTTPException(status_code=503, detail={"error": "storage_unavailable", "message": str(exc)}) from exc


@router.post("", status_code=201, response_model=WorkingCopyCreated)
def create_working_copy(
    body: WorkingCopyCreate,
    response: Response,
    who: tuple[Any, str] = Depends(_person),
    svc: WorkingCopies = Depends(_wc),
) -> dict:
    user, user_id = who
    row, created, pinned = _run(
        lambda: svc.create(
            user,
            user_id,
            artifact_id=body.artifact_id,
            title=body.title,
            mode=body.mode,
            page_id=body.page_id,
            parent_working_copy_id=body.parent_working_copy_id,
        )
    )
    if not created:
        response.status_code = 200
    else:
        log_safe(
            user_id=user_id,
            action="artifact.working_copy.create",
            resource=row["id"],
            params={
                "artifact_id": row["artifact_id"],
                "page_id": row["page_id"],
                "parent_working_copy_id": row.get("parent_working_copy_id"),
                "mode": row["mode"],
            },
        )
    return {**row, "pinned": pinned}


@router.get("", response_model=WorkingCopiesResponse)
def list_working_copies(
    limit: int = Query(default=50, ge=1, le=100),
    cursor: str | None = Query(default=None, max_length=300),
    who: tuple[Any, str] = Depends(_person),
    svc: WorkingCopies = Depends(_wc),
) -> dict:
    user, user_id = who
    return _run(lambda: svc.list_mine(user, user_id, limit=limit, cursor=cursor))


@router.get("/{working_copy_id}", response_model=WorkingCopyOut)
def get_working_copy(
    working_copy_id: str, who: tuple[Any, str] = Depends(_person), svc: WorkingCopies = Depends(_wc)
) -> dict:
    user, user_id = who

    def load() -> dict:
        row = svc.get(user, user_id, working_copy_id)
        return {**row, **svc.draft_context(user_id, row), "blocked": svc.blocked(user, row)}

    return _run(load)


@router.put("/{working_copy_id}", response_model=WorkingCopySaved)
def save_working_copy(
    working_copy_id: str,
    body: WorkingCopyUpdate,
    who: tuple[Any, str] = Depends(_person),
    svc: WorkingCopies = Depends(_wc),
) -> dict:
    user, user_id = who
    return _run(
        lambda: svc.update(
            user,
            user_id,
            working_copy_id,
            markdown=body.markdown,
            title=body.title,
            expected_revision=body.expected_revision,
        )
    )


@router.post("/{working_copy_id}/rebase", response_model=WorkingCopySaved)
def rebase_working_copy(
    working_copy_id: str,
    body: WorkingCopyRebase,
    who: tuple[Any, str] = Depends(_person),
    svc: WorkingCopies = Depends(_wc),
) -> dict:
    user, user_id = who
    row = _run(
        lambda: svc.rebase(
            user,
            user_id,
            working_copy_id,
            to_version=body.to_version,
            expected_revision=body.expected_revision,
            markdown=body.markdown if "markdown" in body.model_fields_set and body.markdown is not None else OMITTED,
            title=body.title if "title" in body.model_fields_set and body.title is not None else OMITTED,
        )
    )
    log_safe(
        user_id=user_id,
        action="artifact.working_copy.rebase",
        resource=working_copy_id,
        params={
            "artifact_id": row["artifact_id"],
            "page_id": row["page_id"],
            "to_version": body.to_version,
            "revision": row["revision"],
            "replaced_text": body.markdown is not None,
        },
    )
    return row


@router.delete("/{working_copy_id}", status_code=204)
def delete_working_copy(
    working_copy_id: str,
    expected_revision: int | None = Query(
        default=None,
        ge=1,
        description="Delete only if the copy is still at this revision and was never published; otherwise 409 stale_revision and the copy is kept.",
    ),
    who: tuple[Any, str] = Depends(_person),
    svc: WorkingCopies = Depends(_wc),
) -> Response:
    _user, user_id = who
    row = _run(lambda: svc.delete(user_id, working_copy_id, expected_revision))
    log_safe(
        user_id=user_id,
        action="artifact.working_copy.delete",
        resource=working_copy_id,
        params={
            "artifact_id": row["artifact_id"],
            "page_id": row.get("page_id"),
            "revision": row["revision"],
            "discarded_pages": row.get("discarded_pages", 0),
        },
    )
    return Response(status_code=204)


def _guard_first_publish(request: Request, user: Any, row: dict, working_copy_id: str) -> None:
    from app.auth.critical_actions import require_person_ok_to_publish

    if row.get("artifact_id") is None and row.get("page_id") is None:
        require_person_ok_to_publish(request, user, None, resource=f"working_copy:{working_copy_id}")


@router.post("/{working_copy_id}/publish", response_model=WorkingCopyPublished)
def publish_working_copy(
    working_copy_id: str,
    body: WorkingCopyPublish,
    request: Request,
    who: tuple[Any, str] = Depends(_person),
    svc: WorkingCopies = Depends(_wc),
) -> dict:
    user, user_id = who
    _guard_first_publish(request, user, _run(lambda: svc.get(user, user_id, working_copy_id)), working_copy_id)
    result = _run(
        lambda: svc.publish(
            user,
            user_id,
            working_copy_id,
            revision=body.revision,
            summary=body.summary if "summary" in body.model_fields_set else OMITTED,
            keywords=body.keywords if "keywords" in body.model_fields_set else OMITTED,
            snapshot_cover=body.snapshot_cover,
            initiating_page=None if body.initiating_page is None else body.initiating_page.model_dump(),
        )
    )
    artifact, version = result["artifact"], result["version"]
    log_safe(
        user_id=user_id,
        action="artifact.working_copy.publish",
        resource=str(artifact.get("id") or version["artifact_id"]),
        params={
            "working_copy_id": working_copy_id,
            "page_id": result.get("page_id"),
            "version": version["number"],
            "revision": body.revision,
            "status": result.get("status", "complete"),
            "pages": [
                {"working_copy_id": page["working_copy_id"], "outcome": page["outcome"]}
                for page in result.get("pages") or []
            ],
        },
    )
    return svc.publish_body(result)


def _html_preview_source(actor: Any, working_copy_id: str, body: WorkingCopyPreview) -> dict | None:
    from src.artifacts.html_working_copies import HtmlWorkingCopies
    from src.artifacts.service import service
    from src.repositories import artifact_html_working_copies_repo

    try:
        artifact_html_working_copies_repo()
    except Exception:  # noqa: BLE001 -- backends without HTML working copies have none to find
        return None
    try:
        return _run(
            lambda: HtmlWorkingCopies(service()).preview_source(actor, working_copy_id, body.revision, body.vs_revision)
        )
    except HTTPException as exc:
        if isinstance(exc.detail, dict) and exc.detail.get("error") == "working_copy_not_found":
            return None
        raise


def _markdown_preview_source(actor: Any, working_copy_id: str, body: WorkingCopyPreview) -> dict | None:
    from src.artifacts.markdown_agnes_edits import MarkdownAgnesEdits
    from src.artifacts.service import service

    if body.vs_revision is None:
        return None
    return _run(
        lambda: MarkdownAgnesEdits(service()).preview_source(actor, working_copy_id, body.revision, body.vs_revision)
    )


@router.post("/{working_copy_id}/preview-code", response_model=WorkingCopyPreviewCode)
def mint_preview_code(
    working_copy_id: str,
    body: WorkingCopyPreview,
    request: Request,
    who: tuple[Any, str] = Depends(_person),
    svc: WorkingCopies = Depends(_wc),
) -> Response:
    from app import instance_config
    from app.artifacts.headers import main_origin
    from app.artifacts.reader_auth import EMBED_CODE_TTL_SECONDS, origin_binding
    from app.coordination.factory import coordination
    from src.artifacts.secrets import new_handoff_code, preview_code_key

    _user, user_id = who
    html_copy = _html_preview_source(who[0], working_copy_id, body)
    markdown_copy = None if html_copy is not None else _markdown_preview_source(who[0], working_copy_id, body)
    row = (
        html_copy or markdown_copy or _run(lambda: svc.preview_source(who[0], user_id, working_copy_id, body.revision))
    )
    config = instance_config.artifacts_config()
    host = (config.get("host") or "").strip().lower().rstrip(".")
    if not config.get("enabled") or not host:
        raise HTTPException(status_code=404, detail={"error": "artifacts_disabled"})
    binding = origin_binding(request, human_id(who[0]))
    if binding is None:
        raise HTTPException(status_code=403, detail={"error": "preview_codes_interactive_only"})
    code = new_handoff_code()
    payload = {
        "working_copy_id": row["id"],
        "revision": int(row["revision"]),
        "user_id": user_id,
        "host": host,
        "parent": main_origin(),
        "binding": binding,
    }
    if html_copy is not None or markdown_copy is not None:
        payload["kind"] = "html" if html_copy is not None else "markdown"
        payload["revision"] = body.revision
        payload["vs_revision"] = body.vs_revision
    coordination().kv_set(preview_code_key(code), json.dumps(payload), ttl_s=EMBED_CODE_TTL_SECONDS)
    log_safe(
        user_id=user_id,
        action="artifact.working_copy.preview_code",
        resource=working_copy_id,
        params={"revision": int(payload["revision"]), "vs_revision": payload.get("vs_revision")},
    )
    url = f"{instance_config.artifacts_origin(host)}/w/{row['id']}/preview?c={code}"
    return JSONResponse({"url": url, "expires_in": EMBED_CODE_TTL_SECONDS}, headers={"cache-control": "no-store"})
