from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable, Iterator
from typing import Any

from fastapi import Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response, StreamingResponse
from starlette.requests import ClientDisconnect

from src.artifacts import assets as asset_service
from src.artifacts import comment_images
from src.artifacts.errors import ArtifactError, InvalidContent, NotFound, TooLarge


MAX_UPLOADS_PER_PERSON = 2

_running: dict[str, int] = {}
_running_lock = threading.Lock()


@contextlib.contextmanager
def person_slot(user_id: str) -> Iterator[None]:
    with _running_lock:
        if _running.get(user_id, 0) >= MAX_UPLOADS_PER_PERSON:
            raise ArtifactError(
                "too_many_uploads",
                429,
                f"you already have {MAX_UPLOADS_PER_PERSON} images uploading; wait for them to finish",
            )
        _running[user_id] = _running.get(user_id, 0) + 1
    try:
        yield
    finally:
        with _running_lock:
            left = _running.get(user_id, 1) - 1
            if left > 0:
                _running[user_id] = left
            else:
                _running.pop(user_id, None)


def _guard(svc: Any, actor: dict, artifact_id: str) -> Callable[..., None]:
    def check(conn: Any = None) -> None:
        from src import request_memo

        request_memo.clear()
        artifact = svc.repo.get(artifact_id) if conn is None else svc.repo.get_in(conn, artifact_id)
        if artifact is None:
            raise NotFound("no such artifact")
        svc.comment_image_uploader(actor=actor, artifact=artifact)

    return check


def _declared_length(request: Request) -> int | None:
    raw = request.headers.get("content-length")
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _authorize(svc: Any, actor: dict, artifact: dict) -> str:
    asset_service.require_enabled()
    return str(svc.comment_image_uploader(actor=actor, artifact=artifact))


async def receive(request: Request, *, svc: Any, actor: dict, artifact: dict) -> tuple[dict, bool, str]:
    comment_images.require_upload_content_type(request.headers.get("content-type"))
    artifact_id = str(artifact["id"])
    user_id = await run_in_threadpool(_authorize, svc, actor, artifact)
    limit = comment_images.max_bytes()
    declared = _declared_length(request)
    if declared is not None and declared > limit:
        raise comment_images.too_large(limit)
    try:
        with person_slot(user_id):
            await run_in_threadpool(svc.charge_comment_image, actor=actor, artifact_id=artifact_id)
            with asset_service.upload_slot():
                spool = asset_service.AssetSpool(limit)
                try:
                    async for chunk in request.stream():
                        try:
                            spool.write(chunk)
                        except TooLarge as exc:
                            raise comment_images.too_large(limit) from exc
                    spool.close()
                    if spool.size == 0:
                        raise InvalidContent("the image is empty")
                    comment_images.require_image(asset_service.classify(spool.head)[1])
                    row, created = await run_in_threadpool(
                        asset_service.upload,
                        artifact_id=artifact_id,
                        actor_id=user_id,
                        spool=spool,
                        filename=None,
                        authorize=_guard(svc, actor, artifact_id),
                        store=svc.store,
                        holder=comment_images.lease_holder(user_id),
                    )
                finally:
                    spool.discard()
    except ClientDisconnect as exc:
        raise ArtifactError("upload_interrupted", 400, "the upload was cut off before it finished") from exc
    return row, created, user_id


def body(row: dict) -> dict[str, Any]:
    return {
        "sha256": row["sha256"],
        "marker": asset_service.MARKER_PREFIX + row["sha256"],
        "media_type": row["media_type"],
        "size": int(row["size"]),
    }


def respond(request: Request, row: dict | None, store: Any) -> Response:
    from app.artifacts import asset_delivery
    from app.artifacts.headers import apply_asset_headers

    if row is None or int(row["size"]) <= 0:
        return asset_delivery.not_found()
    sha256 = str(row["sha256"])
    size = int(row["size"])
    headers = asset_delivery.base_headers(row, sha256)
    kind, start, end = asset_delivery.choose_range(
        request.headers.get("range"), request.headers.get("if-range"), size, sha256
    )
    if kind == "unsatisfiable":
        refused = Response(status_code=416, headers={**headers, "content-range": f"bytes */{size}"})
        refused.headers["content-length"] = "0"
        apply_asset_headers(refused)
        return refused
    try:
        chunks = iter(store.iter_range(row["object_key"], start, end))
        first = next(chunks, None)
    except KeyError:
        return asset_delivery.not_found()
    if first is None:
        return asset_delivery.not_found()

    def stream() -> Iterator[bytes]:
        yield first
        yield from chunks

    headers["content-length"] = str(end - start + 1)
    headers["content-disposition"] = "inline"
    if kind == "partial":
        headers["content-range"] = f"bytes {start}-{end}/{size}"
    response = StreamingResponse(stream(), status_code=206 if kind == "partial" else 200, headers=headers)
    apply_asset_headers(response)
    return response
