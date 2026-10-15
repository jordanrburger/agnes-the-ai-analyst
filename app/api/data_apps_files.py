from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from app.api.data_apps import _app_url, _effective_config, _feature_gate, _get_row_or_404
from app.api.data_apps_tables import _authorize
from app.auth.dependencies import get_current_user, reject_keboola_header_credential
from app.auth.rate_limit import limiter as _rate_limiter
from app.switches import switch_value
from src.data_apps import files, files_service, files_store
from src.repositories import data_app_files_repo
from src.repositories.data_app_files_pg import FilesQuotaExceeded

router = APIRouter(prefix="/api/data-apps", tags=["data-apps"])


class DataAppFileOut(BaseModel):
    path: str
    content_type: str
    size_bytes: int
    sha256: str
    uploaded_by: str
    uploaded_at: str | None = None
    updated_at: str | None = None
    serve_path: str
    url: str


class DataAppFilePutOut(DataAppFileOut):
    created: bool


class DataAppFilesOut(BaseModel):
    files: list[DataAppFileOut]
    count: int
    total_bytes: int


_FILE_ERROR_STATUS = {
    "file_too_large": 413,
    "content_type_not_allowed": 415,
}


def _files_gate() -> None:
    if not switch_value("data_apps_files"):
        raise HTTPException(status_code=503, detail={"error": "data_app_files_unavailable", "reason": "coming_soon"})


def _with_url(slug: str, item: dict[str, Any]) -> dict[str, Any]:
    return {**item, "url": f"{_app_url(slug, _effective_config())}{item['serve_path']}"}


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, files.FileError):
        return HTTPException(
            status_code=_FILE_ERROR_STATUS.get(exc.code, 422), detail={"error": exc.code, **exc.detail}
        )
    if isinstance(exc, FilesQuotaExceeded):
        return HTTPException(status_code=413, detail={"error": exc.code, **exc.detail})
    if isinstance(exc, files_store.FilesStoreUnavailable):
        return HTTPException(status_code=503, detail={"error": "data_app_files_unavailable", "reason": exc.reason})
    if isinstance(exc, files_service.StoreWriteFailed):
        return HTTPException(status_code=502, detail={"error": "object_store_error"})
    if isinstance(exc, files_service.FileNotFound):
        return HTTPException(status_code=404, detail={"error": "file_not_found"})
    if isinstance(exc, files_service.FileLocked):
        return HTTPException(status_code=409, detail={"error": "file_locked"})
    raise exc


_HANDLED = (
    files.FileError,
    FilesQuotaExceeded,
    files_store.FilesStoreUnavailable,
    files_service.StoreWriteFailed,
    files_service.FileNotFound,
    files_service.FileLocked,
)


async def _read_capped_body(request: Request, max_bytes: int) -> bytes:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > max_bytes:
        raise HTTPException(status_code=413, detail={"error": "file_too_large", "max_bytes": max_bytes})
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(status_code=413, detail={"error": "file_too_large", "max_bytes": max_bytes})
        chunks.append(chunk)
    return b"".join(chunks)


@router.get("/{slug}/files", response_model=DataAppFilesOut)
def list_data_app_files(
    slug: str,
    request: Request,
    prefix: str | None = Query(None, max_length=files.MAX_PATH_CHARS),
    limit: int | None = Query(None, ge=1, le=files_service.LIST_MAX_LIMIT),
    user: Any = Depends(get_current_user),
):
    _feature_gate()
    row = _get_row_or_404(slug)
    _authorize(request, user, row, slug, allow_viewer=False)
    data_app_files_repo()
    _files_gate()
    try:
        result = files_service.list_files(row, prefix=prefix, limit=limit)
    except _HANDLED as exc:
        raise _http_error(exc) from exc
    return {**result, "files": [_with_url(slug, item) for item in result["files"]]}


@router.put(
    "/{slug}/files/{path:path}",
    response_model=DataAppFilePutOut,
    dependencies=[Depends(reject_keboola_header_credential)],
)
@_rate_limiter.limit("120/minute")
async def put_data_app_file(
    request: Request,
    slug: str,
    path: str,
    user: Any = Depends(get_current_user),
):
    _feature_gate()
    row = _get_row_or_404(slug)
    via, _submitted_by, actor_id = _authorize(request, user, row, slug, allow_viewer=False)
    await run_in_threadpool(data_app_files_repo)
    _files_gate()
    limits = files.FileLimits.from_config(_effective_config())
    body = await _read_capped_body(request, limits.max_file_bytes)
    try:
        result = await run_in_threadpool(
            files_service.put_file,
            row,
            path,
            request.headers.get("content-type"),
            body,
            actor_id=actor_id,
            via=via,
            limits=limits,
        )
    except _HANDLED as exc:
        raise _http_error(exc) from exc
    return _with_url(slug, result)


@router.delete(
    "/{slug}/files/{path:path}",
    status_code=204,
    dependencies=[Depends(reject_keboola_header_credential)],
)
def delete_data_app_file(slug: str, path: str, request: Request, user: Any = Depends(get_current_user)):
    _feature_gate()
    row = _get_row_or_404(slug)
    via, _submitted_by, actor_id = _authorize(request, user, row, slug, allow_viewer=False)
    if via == "service_token":
        raise HTTPException(status_code=403, detail="service_token_cannot_delete")
    data_app_files_repo()
    _files_gate()
    try:
        files_service.delete_file(row, path, actor_id=actor_id)
    except _HANDLED as exc:
        raise _http_error(exc) from exc
