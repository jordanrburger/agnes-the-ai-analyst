from __future__ import annotations

from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.api.data_apps import _can_view, _feature_gate, _get_row_or_404, _require_owner_or_admin
from app.auth.dependencies import get_current_user
from src.audit_helpers import log_safe
from src.data_apps import alerts
from src.repositories import data_app_alerts_repo
from src.repositories.data_app_alerts_pg import MAX_WEBHOOKS_PER_APP, WebhookCapReached

router = APIRouter(prefix="/api/data-apps", tags=["data-apps"])

AlertEvent = Literal["deploy_succeeded", "deploy_failed", "app_error"]


class DataAppAlertsUpdate(BaseModel):
    events: list[AlertEvent] | None = Field(default=None, max_length=3)
    bell: bool | None = None
    telegram: bool | None = None


class DataAppSlackChannelAdd(BaseModel):
    channel: str = Field(min_length=1, max_length=300)


class DataAppWebhookAdd(BaseModel):
    url: str = Field(min_length=1, max_length=2000)
    events: list[AlertEvent] | None = Field(default=None, max_length=3)


class DataAppLastDeliveryOut(BaseModel):
    status: str
    error: str | None = None
    at: str | None = None


class DataAppAlertSettingsOut(BaseModel):
    events: list[AlertEvent]
    bell: bool
    telegram: bool
    telegram_status: Literal["ready", "not_linked", "not_configured"]


class DataAppSlackChannelOut(BaseModel):
    channel_id: str
    created_at: str | None = None
    last_delivery: DataAppLastDeliveryOut | None = None


class DataAppWebhookOut(BaseModel):
    id: str
    url: str
    events: list[AlertEvent]
    active: bool
    failures: int
    disabled_reason: str | None = None
    created_at: str | None = None
    last_delivery: DataAppLastDeliveryOut | None = None


class DataAppWebhookCreatedOut(DataAppWebhookOut):
    secret: str


class DataAppAlertsOut(BaseModel):
    slug: str
    settings: DataAppAlertSettingsOut
    slack_channels: list[DataAppSlackChannelOut]
    webhooks: list[DataAppWebhookOut]
    webhook_limit: int


class DataAppSlackChannelAddedOut(BaseModel):
    channel_id: str
    created: bool


class DataAppDeliveryOut(BaseModel):
    id: str
    event: str
    channel: Literal["bell", "telegram", "slack", "webhook"]
    target: str | None = None
    status: Literal["sent", "failed", "skipped", "suppressed", "pending"]
    error: str | None = None
    attempts: int
    created_at: str | None = None


class DataAppDeliveriesOut(BaseModel):
    slug: str
    data: list[DataAppDeliveryOut]
    has_more: bool = False
    next_cursor: str | None = None


class DataAppTestResultOut(BaseModel):
    channel: Literal["bell", "telegram", "slack", "webhook"]
    target: str | None = None
    status: str
    error: str | None = None


class DataAppAlertsTestOut(BaseModel):
    slug: str
    results: list[DataAppTestResultOut]


def _iso(value: Any) -> str | None:
    return value.isoformat() if hasattr(value, "isoformat") else (str(value) if value else None)


def _gate() -> None:
    from app.instance_config import get_data_app_owner_alerts_enabled

    if not get_data_app_owner_alerts_enabled():
        raise HTTPException(status_code=404, detail="data_app_owner_alerts_disabled")


def _authorized(slug: str, user: dict) -> tuple[dict, Any]:
    _feature_gate()
    _gate()
    row = _get_row_or_404(slug)
    if not _can_view(user, row):
        raise HTTPException(status_code=404, detail="data_app_not_found")
    _require_owner_or_admin(user, row)
    if row.get("is_draft") or row.get("repo_mode") == "linked":
        raise HTTPException(status_code=409, detail="alerts_not_supported")
    return row, data_app_alerts_repo()


def _check_webhook_address(url: str) -> None:
    try:
        parts = urlsplit(url)
        _ = parts.port
    except ValueError:
        raise HTTPException(
            status_code=422,
            detail={"error": "webhook_url_not_allowed", "message": "The address is not a valid URL."},
        ) from None
    if parts.username is not None or parts.password is not None:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "webhook_url_not_allowed",
                "message": "The address must not contain a username or password.",
            },
        )


def _last(delivery: dict | None) -> DataAppLastDeliveryOut | None:
    if delivery is None:
        return None
    return DataAppLastDeliveryOut(
        status=delivery["status"], error=delivery.get("error"), at=_iso(delivery.get("created_at"))
    )


def _webhook_out(hook: dict, last: dict | None = None) -> dict:
    return {
        "id": hook["id"],
        "url": hook["url"],
        "events": hook["events"],
        "active": hook["active"],
        "failures": hook["failures"],
        "disabled_reason": hook.get("disabled_reason"),
        "created_at": _iso(hook.get("created_at")),
        "last_delivery": _last(last),
    }


def _telegram_status(owner_id: str) -> str:
    from src.artifacts.watches import surface_status

    return surface_status(owner_id)["telegram"]


def _settings_out(repo: Any, row: dict) -> dict:
    settings = repo.get_settings(row["id"])
    return {
        "events": settings["events"],
        "bell": settings["bell"],
        "telegram": settings["telegram"],
        "telegram_status": _telegram_status(row["owner_user_id"]),
    }


def _snapshot(slug: str, row: dict, repo: Any) -> dict:
    last = repo.last_delivery_per_target(row["id"])
    return {
        "slug": slug,
        "settings": _settings_out(repo, row),
        "slack_channels": [
            {
                "channel_id": c["channel_id"],
                "created_at": _iso(c.get("created_at")),
                "last_delivery": _last(last.get(("slack", c["channel_id"]))),
            }
            for c in repo.list_slack_channels(row["id"])
        ],
        "webhooks": [_webhook_out(h, last.get(("webhook", h["id"]))) for h in repo.list_webhooks(row["id"])],
        "webhook_limit": MAX_WEBHOOKS_PER_APP,
    }


@router.get("/{slug}/alerts", response_model=DataAppAlertsOut)
async def get_alerts(slug: str, user: dict = Depends(get_current_user)):
    row, repo = await run_in_threadpool(_authorized, slug, user)
    return await run_in_threadpool(_snapshot, slug, row, repo)


@router.put("/{slug}/alerts", response_model=DataAppAlertsOut)
async def update_alerts(slug: str, body: DataAppAlertsUpdate, user: dict = Depends(get_current_user)):
    row, repo = await run_in_threadpool(_authorized, slug, user)
    if body.telegram and await run_in_threadpool(_telegram_status, row["owner_user_id"]) != "ready":
        raise HTTPException(
            status_code=422,
            detail={
                "error": "telegram_not_linked",
                "message": "Link Telegram on the owner's profile page first, then turn Telegram alerts on.",
            },
        )
    await run_in_threadpool(
        lambda: repo.update_settings(
            row["id"], user_id=user["id"], events=body.events, bell=body.bell, telegram=body.telegram
        )
    )
    log_safe(
        user_id=user["id"],
        action="data_app.alerts_update",
        resource=f"data_app:{slug}",
        params={
            "events": body.events,
            "bell": body.bell,
            "telegram": body.telegram,
        },
    )
    return await run_in_threadpool(_snapshot, slug, row, repo)


@router.post("/{slug}/alerts/slack-channels", response_model=DataAppSlackChannelAddedOut)
async def add_slack_channel(slug: str, body: DataAppSlackChannelAdd, user: dict = Depends(get_current_user)):
    row, repo = await run_in_threadpool(_authorized, slug, user)
    try:
        channel_id = alerts.parse_slack_channel(body.channel)
    except alerts.InvalidSlackChannel as exc:
        raise HTTPException(status_code=422, detail={"error": "invalid_slack_channel", "message": str(exc)}) from exc
    _, created = await run_in_threadpool(
        lambda: repo.add_slack_channel(row["id"], channel_id, user_id=row["owner_user_id"])
    )
    log_safe(
        user_id=user["id"],
        action="data_app.alert_slack_channel_add",
        resource=f"data_app:{slug}",
        params={"channel_id": channel_id, "created": created},
    )
    return {"channel_id": channel_id, "created": created}


@router.delete("/{slug}/alerts/slack-channels/{channel_id}", status_code=204)
async def remove_slack_channel(slug: str, channel_id: str, user: dict = Depends(get_current_user)):
    row, repo = await run_in_threadpool(_authorized, slug, user)
    removed = await run_in_threadpool(repo.remove_slack_channel, row["id"], channel_id)
    if not removed:
        raise HTTPException(status_code=404, detail="slack_channel_not_found")
    log_safe(
        user_id=user["id"],
        action="data_app.alert_slack_channel_remove",
        resource=f"data_app:{slug}",
        params={"channel_id": channel_id},
    )
    return Response(status_code=204)


@router.post("/{slug}/alerts/webhooks", response_model=DataAppWebhookCreatedOut)
async def add_webhook(slug: str, body: DataAppWebhookAdd, user: dict = Depends(get_current_user)):
    from app.chat.webhook_delivery import validate_and_resolve
    from src.artifacts.auth_header import require_vault
    from src.artifacts.errors import ArtifactError
    from src.artifacts.secrets import new_signing_key

    row, repo = await run_in_threadpool(_authorized, slug, user)
    _check_webhook_address(body.url)
    try:
        await run_in_threadpool(validate_and_resolve, body.url)
    except ValueError:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "webhook_url_not_allowed",
                "message": "The address must be https and must resolve only to public addresses.",
            },
        ) from None
    try:
        await run_in_threadpool(require_vault)
    except ArtifactError as exc:
        raise HTTPException(status_code=exc.status, detail={"error": exc.code, "message": exc.message}) from exc
    secret = new_signing_key()
    webhook_id = await run_in_threadpool(repo.new_webhook_id)
    sealed = alerts.seal_signing_key(webhook_id=webhook_id, app_id=row["id"], url=body.url, secret=secret)
    try:
        hook = await run_in_threadpool(
            lambda: repo.add_webhook(
                row["id"],
                webhook_id=webhook_id,
                url=alerts.mask_webhook_url(body.url),
                signing_key_enc=sealed,
                events=body.events if body.events is not None else list(alerts.EVENTS),
                user_id=row["owner_user_id"],
            )
        )
    except WebhookCapReached:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "webhook_limit_reached",
                "message": f"An app can have up to {MAX_WEBHOOKS_PER_APP} webhooks; remove one first.",
            },
        ) from None
    log_safe(
        user_id=user["id"],
        action="data_app.alert_webhook_add",
        resource=f"data_app:{slug}",
        params={"webhook_id": webhook_id, "events": hook["events"]},
    )
    return {**_webhook_out(hook), "secret": secret}


@router.delete("/{slug}/alerts/webhooks/{webhook_id}", status_code=204)
async def remove_webhook(slug: str, webhook_id: str, user: dict = Depends(get_current_user)):
    row, repo = await run_in_threadpool(_authorized, slug, user)
    removed = await run_in_threadpool(repo.remove_webhook, row["id"], webhook_id)
    if not removed:
        raise HTTPException(status_code=404, detail="webhook_not_found")
    log_safe(
        user_id=user["id"],
        action="data_app.alert_webhook_remove",
        resource=f"data_app:{slug}",
        params={"webhook_id": webhook_id},
    )
    return Response(status_code=204)


@router.post("/{slug}/alerts/test", response_model=DataAppAlertsTestOut)
async def send_test_alert(slug: str, user: dict = Depends(get_current_user)):
    row, _repo = await run_in_threadpool(_authorized, slug, user)
    outcome = await run_in_threadpool(lambda: alerts.send_test(row, started_by=user["id"]))
    if outcome["limited"]:
        raise HTTPException(
            status_code=429,
            detail={"error": "alerts_test_rate_limited", "message": "Too many tests for this app this hour."},
        )
    log_safe(
        user_id=user["id"],
        action="data_app.alerts_test",
        resource=f"data_app:{slug}",
        params={"destinations": len(outcome["deliveries"])},
    )
    return {
        "slug": slug,
        "results": [
            {"channel": d["channel"], "target": d["target_id"], "status": d["status"], "error": d["error"]}
            for d in outcome["deliveries"]
        ],
    }


@router.get("/{slug}/alerts/deliveries", response_model=DataAppDeliveriesOut)
async def list_alert_deliveries(
    slug: str, limit: int = Query(50, ge=1, le=50), user: dict = Depends(get_current_user)
):
    row, repo = await run_in_threadpool(_authorized, slug, user)
    rows = await run_in_threadpool(lambda: repo.list_deliveries(row["id"], limit=limit))
    return {
        "slug": slug,
        "has_more": False,
        "next_cursor": None,
        "data": [
            {
                "id": d["id"],
                "event": d["event"],
                "channel": d["channel"],
                "target": d["target_id"],
                "status": d["status"],
                "error": d["error"],
                "attempts": d["attempts"],
                "created_at": _iso(d["created_at"]),
            }
            for d in rows
        ],
    }
