from __future__ import annotations

import base64
import hashlib
import json
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.artifacts.access import artifacts_enabled, human_id
from app.auth.dependencies import get_optional_user
from src.artifacts import thumbs
from src.audit_helpers import log_safe

router = APIRouter(prefix="/api/artifacts", tags=["artifacts"])

_CACHE = "private, no-cache"


class ArtifactThumbImage(BaseModel):
    sha: str = Field(description="The sha256 of the WebP, the same value as the list row's thumb.sha entry.")
    webp: str = Field(description="The WebP bytes, base64-encoded.")


def _error(status: int, code: str, message: str, cache: str = _CACHE) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"detail": {"error": code, "message": message}},
        headers={"Cache-Control": cache, "Vary": "Cookie"},
    )


def _etag(user: Any, ids: list[str], width: int, hashes: dict[str, str]) -> str:
    payload = json.dumps(
        [type(user).__name__, human_id(user), width, ids, sorted(hashes.items())], separators=(",", ":")
    )
    return 'W/"' + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32] + '"'


def _audit(user: Any, width: int, requested: int, returned: int, *, not_modified: bool) -> None:
    log_safe(
        user_id=human_id(user),
        action="artifact.thumbs.read",
        params={"width": width, "requested": requested, "returned": returned, "not_modified": not_modified},
    )


def _matches(header: str | None, etag: str) -> bool:
    if not header:
        return False
    bare = etag.removeprefix("W/")
    return any(part.strip().removeprefix("W/") == bare for part in header.split(","))


@router.get(
    "/thumbs",
    response_model=dict[str, ArtifactThumbImage],
    responses={304: {"description": "The bundle the browser holds is still current."}},
)
def get_thumbs(
    request: Request,
    w: int = Query(description="Width of the delivery copies, one of render.previews.sizes."),
    ids: str = Query(default="", max_length=4000, description="Comma-separated artifact ids, at most 50."),
    user: Any = Depends(get_optional_user),
) -> Response:
    """One bundle of small cover thumbnails for a page of artifact cards.

    Returns ``{"<artifact id>": {"sha", "webp"}}`` for each requested artifact the caller may read that has a
    stored delivery copy of width ``w``; anything else is left out silently. Ids are deduplicated and sorted, at
    most 50. Read access is checked again on every request. Cached privately and revalidated on every use
    (``Cache-Control: private, no-cache`` with a weak ``ETag``): an unchanged bundle answers ``304`` without
    image bytes. ``401`` (``no-store``) without a session, ``404`` while artifacts or the
    ``artifact_static_previews`` switch are off.
    """
    if user is None:
        return _error(401, "not_authenticated", "Sign in to load thumbnails.", cache="no-store")
    if not artifacts_enabled() or not thumbs.enabled():
        return _error(404, "thumbs_disabled", "Thumbnails are not available on this instance.")
    if w not in thumbs.sizes():
        return _error(400, "thumb_width_invalid", f"Use one of the widths {list(thumbs.sizes())}.")
    wanted = thumbs.bundle_ids(ids)
    if len(wanted) > thumbs.MAX_BUNDLE_IDS:
        return _error(400, "too_many_ids", f"Ask for at most {thumbs.MAX_BUNDLE_IDS} artifacts at once.")
    hashes = thumbs.bundle_hashes(user, wanted, w)
    etag = _etag(user, wanted, w, hashes)
    headers = {"Cache-Control": _CACHE, "Vary": "Cookie", "ETag": etag}
    if _matches(request.headers.get("if-none-match"), etag):
        _audit(user, w, len(wanted), len(hashes), not_modified=True)
        return Response(status_code=304, headers=headers)
    images = thumbs.bundle_images(hashes, w)
    body = {
        artifact_id: {"sha": sha, "webp": base64.b64encode(images[artifact_id]).decode("ascii")}
        for artifact_id, sha in hashes.items()
        if artifact_id in images
    }
    if len(body) != len(hashes):
        headers["ETag"] = _etag(user, wanted, w, {key: value["sha"] for key, value in body.items()})
    _audit(user, w, len(wanted), len(body), not_modified=False)
    return JSONResponse(content=body, headers=headers)
