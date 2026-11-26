from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from app.api.data_apps import _feature_gate, _get_row_or_404
from app.api.data_apps_tables import _authorize as _authorize_publisher
from app.auth.data_app_viewer import can_view_data_app
from app.auth.dependencies import get_current_user, reject_keboola_header_credential
from app.auth.session_principal import AgentPrincipal
from app.auth.rate_limit import limiter as _rate_limiter
from src.audit_helpers import client_kind_from_user, log_safe
from src.data_apps import signals_service, views_service
from src.data_apps.views import ViewsDeclaration, ViewsError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/data-apps", tags=["data-apps"])


class SignalIn(BaseModel):
    id: str = Field(description="The app's own stable id for the signal; the same id keeps one Inbox item.")
    kind: str = Field(description="A kind declared under `signals` in `agnes-config/views.json`.")
    title: str
    body: str | None = None
    severity: str = Field(default="warning", description="`info`, `warning` or `critical`.")
    tab: str | None = Field(default=None, description="A tab declared in `agnes-config/views.json` to open.")


class SignalsPublishBody(BaseModel):
    signals: list[SignalIn] = Field(
        description="Every signal that needs a person right now. Open signals missing from it are resolved."
    )


class SignalsPublishOut(BaseModel):
    app: str
    open: int
    added: int
    changed: int
    resolved: int


class SignalsStateOut(BaseModel):
    model_config = ConfigDict(extra="allow")

    app: str
    declared: bool
    source: str = ""
    app_state: str = Field(default="", description="`running`, `sleeping`, `stopped`, `error`, `created` and so on.")
    app_deployed: bool = Field(default=False, description="Whether the app has a deployed version to start.")
    can_start: bool = Field(default=False, description="Whether the caller may deploy or restart the app.")
    last_reported_at: str | None = Field(
        default=None, description="When the app last reported its signals, whether or not anything changed."
    )
    last_reported_via: str | None = Field(default=None, description="`publish` or `refresh`.")
    kinds: list[dict[str, Any]] = Field(default_factory=list)
    following: list[str] = Field(default_factory=list)
    follows_all: bool = False
    signals: list[dict[str, Any]] = Field(default_factory=list)


class SignalsFollowBody(BaseModel):
    kinds: list[str] | None = Field(
        default=None, description="The kinds to show in your Inbox and on Home; null follows every declared kind."
    )


def _gate() -> None:
    _feature_gate()
    if not views_service.switch_enabled():
        raise HTTPException(status_code=404, detail="agent_data_app_access_disabled")


def _usable_row(slug: str, user: Any) -> dict[str, Any]:
    row = _get_row_or_404(slug, user=user)
    if views_service.unsupported_row(row) or row.get("repo_mode") == "external":
        raise HTTPException(
            status_code=409,
            detail={"error": "signals_unsupported", "message": "Signals need a deployed hosted app."},
        )
    return row


def _declaration(row: dict[str, Any], *, required: bool) -> ViewsDeclaration | None:
    try:
        declaration = views_service.load_declaration(row)
    except ViewsError as exc:
        status = 502 if exc.code == "views_file_unreadable" else 422
        raise HTTPException(status_code=status, detail={"error": exc.code, **exc.detail}) from exc
    if required and (declaration is None or not declaration.signals):
        raise HTTPException(
            status_code=409,
            detail={
                "error": "signals_not_declared",
                "message": "Declare the kinds of signal under `signals` in agnes-config/views.json first.",
            },
        )
    return declaration


def _signal_error(exc: signals_service.SignalError) -> HTTPException:
    return HTTPException(status_code=422, detail={"error": exc.code, **exc.detail})


def _person_id(user: Any) -> str:
    person = views_service.caller_person_id(user)
    if not person:
        raise HTTPException(status_code=403, detail="forbidden")
    return person


@router.get("/{slug}/signals", response_model=SignalsStateOut)
async def get_data_app_signals(slug: str, user: Any = Depends(get_current_user)):
    _gate()
    row = await run_in_threadpool(_usable_row, slug, user)
    person = _person_id(user)
    if not await run_in_threadpool(can_view_data_app, person, row):
        raise HTTPException(status_code=404, detail="data_app_not_found")
    declaration = await run_in_threadpool(_declaration, row, required=False)
    return await run_in_threadpool(signals_service.state_for, row, declaration, person)


@router.put(
    "/{slug}/signals",
    response_model=SignalsPublishOut,
    dependencies=[Depends(reject_keboola_header_credential)],
)
@_rate_limiter.limit("60/minute")
async def publish_data_app_signals(
    request: Request,
    slug: str,
    payload: SignalsPublishBody,
    user: Any = Depends(get_current_user),
):
    _gate()
    row = await run_in_threadpool(_usable_row, slug, user)
    via, _, actor_id = _authorize_publisher(request, user, row, slug, allow_viewer=False)
    declaration = await run_in_threadpool(_declaration, row, required=True)
    try:
        counts = await run_in_threadpool(
            signals_service.publish, row, declaration, [s.model_dump() for s in payload.signals]
        )
    except signals_service.SignalError as exc:
        raise _signal_error(exc) from exc
    log_safe(
        user_id=actor_id,
        action="data_app.signals_published",
        resource=f"data_app:{slug}",
        params={"via": via, **counts},
        result="success",
        client_kind=client_kind_from_user(user),
    )
    return SignalsPublishOut(app=slug, **counts)


@router.post(
    "/{slug}/signals/snapshots",
    response_model=SignalsPublishOut,
    dependencies=[Depends(reject_keboola_header_credential)],
)
@_rate_limiter.limit("12/minute")
async def refresh_data_app_signals(request: Request, slug: str, user: Any = Depends(get_current_user)):
    _gate()
    row = await run_in_threadpool(_usable_row, slug, user)
    via, _, actor_id = _authorize_publisher(request, user, row, slug, allow_viewer=False)
    declaration = await run_in_threadpool(_declaration, row, required=True)
    try:
        try:
            counts = await run_in_threadpool(signals_service.refresh, row, declaration)
        except signals_service.SignalError as exc:
            if exc.code != "app_not_running" or exc.detail.get("state") != "sleeping":
                raise
            from app.api.data_apps_proxy import _trigger_wake
            from app.api.data_apps_views import _settle_woken_app

            await _trigger_wake(row)
            state, ready = await run_in_threadpool(_settle_woken_app, slug, user)
            if not (ready and state == "running"):
                raise HTTPException(
                    status_code=409,
                    detail={
                        "error": "app_waking",
                        "message": "The app was asleep and is starting. Refresh again in about 30 seconds.",
                    },
                    headers={"Retry-After": "30"},
                ) from exc
            row = await run_in_threadpool(_get_row_or_404, slug, user=user)
            counts = await run_in_threadpool(signals_service.refresh, row, declaration)
    except signals_service.SignalError as exc:
        status = exc.detail.get("status") if isinstance(exc.detail.get("status"), int) else 409
        raise HTTPException(status_code=status, detail={"error": exc.code, **exc.detail}) from exc
    log_safe(
        user_id=actor_id,
        action="data_app.signals_published",
        resource=f"data_app:{slug}",
        params={"via": f"{via}:refresh", **counts},
        result="success",
        client_kind=client_kind_from_user(user),
    )
    return SignalsPublishOut(app=slug, **counts)


@router.put(
    "/{slug}/signals/follow",
    response_model=SignalsStateOut,
    dependencies=[Depends(reject_keboola_header_credential)],
)
async def set_data_app_signals_follow(slug: str, payload: SignalsFollowBody, user: Any = Depends(get_current_user)):
    _gate()
    row = await run_in_threadpool(_usable_row, slug, user)
    person = _person_id(user)
    if not await run_in_threadpool(can_view_data_app, person, row):
        raise HTTPException(status_code=404, detail="data_app_not_found")
    declaration = await run_in_threadpool(_declaration, row, required=True)
    try:
        following = await run_in_threadpool(signals_service.follow, row, declaration, person, payload.kinds)
    except signals_service.SignalError as exc:
        raise _signal_error(exc) from exc
    log_safe(
        user_id=person,
        action="data_app.signals_follow_changed",
        resource=f"data_app:{slug}",
        params={
            "kinds": following,
            "all": payload.kinds is None,
            "agent_id": user.agent_id if isinstance(user, AgentPrincipal) else None,
        },
        result="success",
        client_kind=client_kind_from_user(user),
    )
    return await run_in_threadpool(signals_service.state_for, row, declaration, person)
