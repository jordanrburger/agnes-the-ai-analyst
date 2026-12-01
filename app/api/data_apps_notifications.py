from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.api.data_apps import _feature_gate, _get_row_or_404
from app.api.data_apps_tables import _authorize as _authorize_sender
from app.auth.dependencies import get_current_user, reject_keboola_header_credential
from app.auth.elevation import admin_reach
from app.auth.rate_limit import limiter as _rate_limiter
from src.audit_helpers import client_kind_from_user, log_safe
from src.data_apps import notifications_service, views_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/data-apps", tags=["data-apps"])


class NotificationIn(BaseModel):
    title: str = Field(description="What happened, in one line (up to 200 characters).")
    body: str | None = Field(default=None, description="The detail (up to 380 characters).")
    severity: str = Field(default="info", description="`info`, `warning` or `critical`.")
    to: str = Field(default="owner", description="Who gets it: `owner` or `admins` (only for an app an admin owns).")
    tab: str | None = Field(default=None, description="A tab of the app to open from the Inbox.")
    needs_you: bool = Field(
        default=False,
        description="True when a person has to act: it counts under Needs you on Home; false lands under Updates.",
    )


class NotificationSent(BaseModel):
    app: str
    key: str
    to: str
    recipients: int


def _gate() -> None:
    _feature_gate()
    if not views_service.switch_enabled():
        raise HTTPException(status_code=404, detail="agent_data_app_access_disabled")


def _require_inbox() -> None:
    from src.repositories import notifications_inbox_repo

    notifications_inbox_repo()


def _sender(request: Request, user: Any, slug: str, *, closing: bool = False) -> tuple[dict[str, Any], str, str]:
    row = _get_row_or_404(slug, user=user, allow_trashed=closing)
    unsupported = HTTPException(
        status_code=409,
        detail={
            "error": "notifications_unsupported",
            "message": "Notifications need a hosted app, not a draft, a linked app or one hosted from an external repository.",
        },
    )
    try:
        via, _, actor_id = _authorize_sender(request, user, row, slug, allow_viewer=False)
    except HTTPException as exc:
        if exc.status_code == 400 and views_service.unsupported_row(row):
            raise unsupported from exc
        raise
    if via != "service_token" and str(row["owner_user_id"]) != str(user["id"]) and not admin_reach(user):
        raise HTTPException(status_code=403, detail="forbidden")
    if views_service.unsupported_row(row) or row.get("repo_mode") == "external":
        raise unsupported
    return row, via, actor_id


def _error(exc: notifications_service.NotificationError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"error": exc.code, **exc.detail})


@router.put(
    "/{slug}/notifications/{key}",
    response_model=NotificationSent,
    dependencies=[Depends(reject_keboola_header_credential)],
)
@_rate_limiter.limit("120/minute")
async def send_data_app_notification(
    request: Request,
    slug: str,
    key: str,
    payload: NotificationIn,
    user: Any = Depends(get_current_user),
):
    await run_in_threadpool(_gate)
    await run_in_threadpool(_require_inbox)
    row, via, actor_id = await run_in_threadpool(_sender, request, user, slug)
    try:
        notifications_service.check_key(key)
        fields = notifications_service.normalise(payload.model_dump())
        count = await run_in_threadpool(notifications_service.send, row, key, fields)
    except notifications_service.NotificationError as exc:
        raise _error(exc) from exc
    await run_in_threadpool(
        log_safe,
        user_id=actor_id,
        action="data_app.notification_sent",
        resource=f"data_app:{slug}",
        params={
            "via": via,
            "to": fields["to"],
            "severity": fields["severity"],
            "needs_you": fields["needs_you"],
            "recipients": count,
        },
        result="success",
        client_kind=client_kind_from_user(user),
    )
    return NotificationSent(app=slug, key=key, to=fields["to"], recipients=count)


@router.delete(
    "/{slug}/notifications/{key}",
    status_code=204,
    dependencies=[Depends(reject_keboola_header_credential)],
)
@_rate_limiter.limit("120/minute")
async def close_data_app_notification(request: Request, slug: str, key: str, user: Any = Depends(get_current_user)):
    await run_in_threadpool(_gate)
    await run_in_threadpool(_require_inbox)
    row, via, actor_id = await run_in_threadpool(lambda: _sender(request, user, slug, closing=True))
    try:
        notifications_service.check_key(key)
    except notifications_service.NotificationError as exc:
        raise _error(exc) from exc
    await run_in_threadpool(notifications_service.close, row, key)
    await run_in_threadpool(
        log_safe,
        user_id=actor_id,
        action="data_app.notification_closed",
        resource=f"data_app:{slug}",
        params={"via": via},
        result="success",
        client_kind=client_kind_from_user(user),
    )
    return Response(status_code=204)
