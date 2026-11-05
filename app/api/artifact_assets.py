from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.requests import ClientDisconnect

from app.api.artifacts import _actor, _require_knowledge_spaces, _require_read, _service, _translate
from app.artifacts.access import human_id, require_artifacts_enabled
from src.artifacts import assets as asset_service
from src.artifacts.content_access import ArtifactContentAccess
from src.artifacts.errors import ArtifactError, NotFound
from src.audit_helpers import log_safe

router = APIRouter(
    prefix="/api/artifacts",
    tags=["artifacts"],
    dependencies=[Depends(require_artifacts_enabled), Depends(_require_knowledge_spaces)],
)

_SHA256 = r"^[0-9a-f]{64}$"


class AssetItem(BaseModel):
    artifact_id: str
    sha256: str
    marker: str
    size: int
    media_type: str
    media_class: Literal["image", "video", "audio", "file"]
    filename: str | None = None
    state: Literal["pending", "ready", "deleting"]
    created_by: str | None = None
    created_at: datetime | None = None
    uploaded_at: datetime | None = None
    unused_since: datetime | None = None
    delete_after: datetime | None = None
    references: int | None = None


class AssetUsage(BaseModel):
    count: int
    bytes: int
    max_count: int
    max_bytes: int


class AssetList(BaseModel):
    data: list[AssetItem]
    usage: AssetUsage
    next_after: str | None = None


def _editor(svc: Any, user: Any, pub: dict) -> None:
    ArtifactContentAccess(svc).require_edit(_actor(user), pub)


def _authorizer(svc: Any, user: Any, artifact_id: str) -> Any:
    def check(conn: Any = None) -> None:
        from src import request_memo

        request_memo.clear()
        artifact = svc.repo.get(artifact_id) if conn is None else svc.repo.get_in(conn, artifact_id)
        if artifact is None:
            raise NotFound("Artifact not found")
        _editor(svc, user, artifact)

    return check


def _item(row: dict, *, references: int | None = None) -> dict:
    grace = asset_service.limits()["asset_delete_grace_days"]
    return asset_service.public(row, grace_days=grace, references=references)


def _assets() -> Any:
    from src.repositories import artifact_assets_repo

    return artifact_assets_repo()


@router.put(
    "/{artifact_id}/assets",
    response_model=AssetItem,
    responses={200: {"model": AssetItem, "description": "The same bytes were already stored."}},
    status_code=201,
)
async def upload_asset(
    artifact_id: str,
    request: Request,
    ctx: Any = Depends(_require_read),
    svc: Any = Depends(_service),
) -> JSONResponse:
    """Store an image, video, audio clip or file as an immutable asset of the artifact.

    The request body is the raw file, streamed and capped by `artifacts.limits.max_asset_bytes`; an optional
    `X-Filename` header (percent-encoded UTF-8) is kept as a label only. The type is decided by the server from the bytes: PNG, JPEG,
    GIF and WebP images, MP4 and WebM video, MP3 and Ogg audio; everything else (SVG, HTML and PDF included)
    is stored as an opaque `file`. The asset is named by the SHA-256 of its bytes, so sending the same bytes
    again answers `200` with the existing asset. Editor access or an agent content grant; the artifact's
    assets are capped in count and in total size. `409 upload_in_progress` or `409 asset_deleting` mean retry
    the same upload shortly; `429 too_many_uploads` means the server is busy. An uploaded asset that no page
    uses is kept for `artifacts.limits.asset_delete_grace_days` after its last use and then deleted. Answers
    `404 artifact_knowledge_spaces_disabled` while the `artifact_knowledge_spaces` switch is off.
    """
    user, pub, _level = ctx
    actor_id = human_id(user)
    try:
        await run_in_threadpool(_editor, svc, user, pub)
        filename = asset_service.clean_filename(request.headers.get("X-Filename"))
        limit = asset_service.limits()["max_asset_bytes"]
        with asset_service.upload_slot():
            spool = asset_service.AssetSpool(limit)
            try:
                async for chunk in request.stream():
                    spool.write(chunk)
                row, created = await run_in_threadpool(
                    asset_service.upload,
                    artifact_id=pub["id"],
                    actor_id=actor_id,
                    spool=spool,
                    filename=filename,
                    authorize=_authorizer(svc, user, pub["id"]),
                    store=svc.store,
                )
            finally:
                spool.discard()
    except ClientDisconnect as exc:
        raise _translate(ArtifactError("upload_interrupted", 400, "the upload was cut off before it finished")) from exc
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=actor_id,
        action="artifact.asset.uploaded",
        resource=pub["id"],
        params={
            "sha256": row["sha256"],
            "size": int(row["size"]),
            "media_class": row["media_class"],
            "deduplicated": not created,
        },
    )
    body = AssetItem(**_item(row)).model_dump(mode="json")
    return JSONResponse(body, status_code=201 if created else 200)


@router.get("/{artifact_id}/assets", response_model=AssetList)
def list_assets(
    after: str | None = Query(default=None, pattern=_SHA256),
    limit: int = Query(default=100, ge=1, le=500),
    ctx: Any = Depends(_require_read),
    svc: Any = Depends(_service),
) -> dict:
    """List the artifact's stored assets with the artifact's asset usage and limits.

    Editor access or an agent content grant. Continue with `after` set to `next_after`.
    """
    user, pub, _level = ctx
    try:
        _editor(svc, user, pub)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    assets = _assets()
    rows = assets.list_ready(pub["id"], after=after, limit=limit + 1)
    more = len(rows) > limit
    rows = rows[:limit]
    usage = assets.usage(pub["id"])
    configured = asset_service.limits()
    return {
        "data": [_item(row) for row in rows],
        "usage": {
            **usage,
            "max_count": configured["max_assets_per_artifact"],
            "max_bytes": configured["max_asset_bytes_per_artifact"],
        },
        "next_after": rows[-1]["sha256"] if more and rows else None,
    }


@router.get("/{artifact_id}/assets/{sha256}", response_model=AssetItem)
def show_asset(
    sha256: str = Path(pattern=_SHA256),
    ctx: Any = Depends(_require_read),
    svc: Any = Depends(_service),
) -> dict:
    """Show one stored asset: its type, size, label, the marker to write into a page and when it is deleted if unused.

    Editor access or an agent content grant.
    """
    user, pub, _level = ctx
    try:
        _editor(svc, user, pub)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    assets = _assets()
    row = assets.get(pub["id"], sha256)
    if row is None or row["state"] != "ready":
        raise _translate(NotFound("no such asset"))
    return _item(row, references=assets.ref_count(pub["id"], sha256))


def _preview_row(svc: Any, user: Any, pub: dict, sha256: str) -> dict | None:
    try:
        _authorizer(svc, user, pub["id"])()
    except ArtifactError:
        return None
    row = _assets().get(pub["id"], sha256)
    if row is None or row["state"] != "ready":
        return None
    return row


_BINARY = {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}


@router.get(
    "/{artifact_id}/assets/{sha256}/preview",
    response_model=None,
    response_class=Response,
    responses={
        200: {"description": "The stored bytes.", "content": _BINARY},
        206: {"description": "The requested byte range.", "content": _BINARY},
        404: {"description": "No such asset, or the caller may not edit the artifact."},
        416: {"description": "The range is outside the file."},
    },
)
async def preview_asset(
    request: Request,
    sha256: str = Path(pattern=_SHA256),
    ctx: Any = Depends(_require_read),
    svc: Any = Depends(_service),
) -> Response:
    """Stream a ready asset to an editor's own page, so the editor can show it before it is published.

    Editor access or an agent content grant, the signed-in session of the main origin. Served with the
    locked-down asset headers, single `Range` requests and `ETag`, from the stored bytes only; a type that is
    not an inline image, video or audio clip is sent as an attachment. Anyone else, an unknown hash and an
    asset that is still being uploaded get the same empty `404`. Never recorded as a read, and the link is
    never part of the stored document: the page keeps `agnes-asset:<sha256>`.
    """
    from app.artifacts import asset_delivery

    user, pub, _level = ctx
    row = await run_in_threadpool(_preview_row, svc, user, pub, sha256)
    if row is None:
        return asset_delivery.not_found()
    return await asset_delivery.respond(request, row, sha256)


@router.delete("/{artifact_id}/assets/{sha256}", status_code=204)
def delete_asset(
    sha256: str = Path(pattern=_SHA256),
    ctx: Any = Depends(_require_read),
    svc: Any = Depends(_service),
) -> Response:
    """Mark an asset that no page uses as unused now, so it is deleted after `artifacts.limits.asset_delete_grace_days`.

    Editor access or an agent content grant. An asset a page still uses answers `409 asset_in_use`. Repeating
    the call is safe and restarts the grace period; `GET` the asset to see when it is deleted.
    """
    user, pub, _level = ctx
    try:
        _editor(svc, user, pub)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    try:
        outcome, row = _assets().mark_unused(pub["id"], sha256, guard=_authorizer(svc, user, pub["id"]))
    except ArtifactError as exc:
        raise _translate(exc) from exc
    if outcome == "missing" or (row is not None and row["state"] == "deleting"):
        raise _translate(NotFound("no such asset"))
    if outcome == "not_ready":
        raise _translate(ArtifactError("asset_not_ready", 409, "this asset is still being uploaded"))
    if outcome == "in_use":
        raise _translate(
            ArtifactError("asset_in_use", 409, "a page still uses this asset", hint="remove it from the page first")
        )
    assert row is not None
    log_safe(
        user_id=human_id(user),
        action="artifact.asset.deleted",
        resource=pub["id"],
        params={"sha256": sha256, "size": int(row["size"])},
    )
    return Response(status_code=204)
