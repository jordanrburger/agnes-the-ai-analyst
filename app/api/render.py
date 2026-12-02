from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.auth.dependencies import get_current_user
from app.render.policy import RenderRefused

router = APIRouter(prefix="/api/render-jobs", tags=["render"])


class RenderJobCreate(BaseModel):
    url: str | None = Field(default=None, max_length=2048)
    artifact_id: str | None = Field(default=None, max_length=200)
    version: int | None = Field(default=None, ge=1)
    viewports: list[str] | None = Field(default=None, max_length=3)
    wait_ms: int | None = Field(default=None, ge=0, le=30000)
    color_scheme: Literal["light", "dark"] | None = None
    full_page: bool = False


class RenderScreenshotOut(BaseModel):
    url: str
    sha256: str
    bytes: int


class RenderFailedRequestOut(BaseModel):
    url: str
    error: str | None = None
    status: int | None = None


class RenderLiveQueryOut(BaseModel):
    name: str
    state: Literal["ready", "failed", "refused", "timed_out", "pending", "not_requested"]
    reason: str | None = None
    rows: int | None = None
    generation: int | None = None


class RenderLiveDataOut(BaseModel):
    state: Literal["ready", "partial", "unstable", "refused", "failed", "timed_out", "unobservable", "not_applicable"]
    reason: str | None = None
    summary: str | None = None
    queries: list[RenderLiveQueryOut] = Field(default_factory=list)


class RenderViewportOut(BaseModel):
    label: str = ""
    width: int = 0
    height: int = 0
    final_url: str | None = None
    http_status: int | None = None
    ready: bool = False
    timed_out: bool = False
    skipped: str | None = None
    console_errors: list[str] = Field(default_factory=list)
    page_errors: list[str] = Field(default_factory=list)
    failed_requests: list[RenderFailedRequestOut] = Field(default_factory=list)
    horizontal_overflow: bool = False
    text_chars: int = 0
    live_data: RenderLiveDataOut | None = None
    screenshot: RenderScreenshotOut | None = None


class RenderTargetOut(BaseModel):
    kind: Literal["url", "artifact"]
    url: str | None = None
    artifact_id: str | None = None
    version: int | None = None
    version_sha256: str | None = None


class RenderViewportShapeOut(BaseModel):
    label: str
    width: int
    height: int


class RenderConfigOut(BaseModel):
    viewports: list[RenderViewportShapeOut] = Field(default_factory=list)
    wait_ms: int = 0
    color_scheme: str = "light"
    full_page: bool = False


class RenderJobOut(BaseModel):
    id: str
    status: Literal["queued", "running", "done", "failed", "cancelled"]
    outcome: Literal["rendered", "errors_found"] | None = None
    error: str | None = None
    target: RenderTargetOut
    config: RenderConfigOut
    viewports: list[RenderViewportOut] = Field(default_factory=list)
    live_data: RenderLiveDataOut | None = None
    created_at: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    expires_at: str | None = None
    notice: str


def _refused(exc: RenderRefused) -> HTTPException:
    detail: dict[str, Any] = {"error": exc.code}
    if exc.message:
        detail["message"] = exc.message
    return HTTPException(status_code=exc.status, detail=detail)


@router.post("", status_code=202, response_model=RenderJobOut)
def create_render_job(body: RenderJobCreate, request: Request, user: Any = Depends(get_current_user)) -> dict:
    """Queue one render of a URL or an artifact version.

    Give exactly one of ``url`` or ``artifact_id`` (``version`` defaults to the
    newest live version). ``viewports`` are ``desktop``, ``tablet``, ``phone``
    or ``WIDTHxHEIGHT``, at most three. Poll ``GET /api/render-jobs/{id}``.
    """
    from app.render import service
    from app.render.grants import request_credential

    try:
        job = service.submit(
            user,
            origin=request_credential(request),
            url=body.url,
            artifact_id=body.artifact_id,
            version=body.version,
            viewports=body.viewports,
            wait_ms=body.wait_ms,
            color_scheme=body.color_scheme,
            full_page=body.full_page,
        )
    except RenderRefused as exc:
        raise _refused(exc) from exc
    return service.public_view(job)


@router.get("/{job_id}", response_model=RenderJobOut)
def get_render_job(job_id: str, user: Any = Depends(get_current_user)) -> dict:
    """One render job of the caller: status, findings per viewport, screenshot links.

    ``live_data`` other than ready or not_applicable makes the outcome errors_found, except unobservable with
    reason runner_without_live_data (a render runner older than the server), which is reported but not counted.
    """
    from app.render import service

    try:
        job = service.job_for_caller(user, job_id)
    except RenderRefused as exc:
        raise _refused(exc) from exc
    return service.public_view(job)


@router.get(
    "/{job_id}/screenshots/{idx}",
    response_class=Response,
    responses={200: {"content": {"image/png": {}}}},
)
def get_render_screenshot(job_id: str, idx: int, user: Any = Depends(get_current_user)) -> Response:
    """The PNG screenshot of one viewport of the caller's render job."""
    from app.render import service

    try:
        png = service.screenshot_for_caller(user, job_id, idx)
    except RenderRefused as exc:
        raise _refused(exc) from exc
    return Response(content=png, media_type="image/png", headers={"cache-control": "private, no-store"})
