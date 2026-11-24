from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, field_validator

from app.auth.dependencies import require_person_credential, revocable_credential_id
from src.audit_helpers import log_safe
from src.push.config import apns_config, apns_enabled, credentials_ready, max_devices_per_user, registrations_per_hour
from src.push.statuses import KNOWN_CAPABILITIES

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/me/push-devices", tags=["push-devices"])
opened_router = APIRouter(prefix="/api/v1/me/push-deliveries", tags=["push-devices"])

DEVICE_TOKEN_PATTERN = r"^[0-9a-fA-F]{64,200}$"


def require_user_pat(request: Request, user: dict = Depends(require_person_credential)) -> dict:
    payload = getattr(request.state, "token_payload", None) or {}
    if payload.get("typ") != "pat" or not revocable_credential_id(request):
        raise HTTPException(
            status_code=403,
            detail={
                "error": "user_pat_required",
                "message": "Registering a push device needs your own personal access token.",
            },
        )
    return user


class PushDeviceRegistration(BaseModel):
    device_token: str = Field(pattern=DEVICE_TOKEN_PATTERN)

    @field_validator("device_token")
    @classmethod
    def _even_normalized(cls, value: str) -> str:
        if len(value) % 2:
            raise ValueError("device_token must be whole bytes of hex")
        return value.lower()

    environment: Literal["sandbox", "production"]
    capabilities: list[str] = Field(
        default_factory=list,
        max_length=16,
        description="What this app build supports. Names the server does not know are ignored.",
    )
    alert_level: Literal["everything", "needs_you"] | None = Field(
        default=None,
        description="Which push notifications this phone gets. Omitted keeps the stored choice of the same registration.",
    )


class PushDeviceRegistered(BaseModel):
    """A push device registered to the caller. Registering the same token again returns the same id."""

    id: str
    registration_generation: int
    capabilities: list[str] = []
    alert_level: Literal["everything", "needs_you"] = "everything"


class PushDeviceItem(BaseModel):
    id: str
    environment: str
    topic: str
    registration_generation: int
    created_at: datetime
    last_seen_at: datetime
    capabilities: list[str] = []
    alert_level: Literal["everything", "needs_you"] = "everything"


class PushDeviceList(BaseModel):
    """The caller's active push devices. Never a device token."""

    devices: list[PushDeviceItem]


class PushOpened(BaseModel):
    delivery_id: str = Field(min_length=1, max_length=64)


def _error(status_code: int, code: str, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"error": code}, headers=headers)


def _registration_allowed(user_id: str) -> bool:
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination

    bucket = int(time.time() // 3600)
    try:
        count = coordination().incr(f"push:register:{user_id}:{bucket}", ttl_s=3600)
    except CoordinationUnavailable:
        logger.warning("push registration rate limit skipped: coordination backend unavailable")
        return True
    return count <= registrations_per_hour()


@router.put(
    "",
    response_model=PushDeviceRegistered,
    responses={
        403: {"description": "user_pat_required"},
        409: {"description": "push_device_limit"},
        429: {"description": "push_registration_rate_limited"},
        503: {"description": "push_not_enabled: push is off or not set up for the requested environment"},
    },
)
def register_push_device(request: Request, body: PushDeviceRegistration, user: dict = Depends(require_user_pat)):
    """Register the caller's iPhone for push notifications.

    Binds the device token to the caller and to the personal access token that registered it. A token already
    bound to another account is rebound to the caller, so the earlier account stops receiving its push notifications.
    Registering again replaces the capabilities, so a build without them stops getting the notifications that need
    them, and updates ``alert_level`` when it is sent; a rebound token starts at ``everything`` unless it is sent.
    """
    config = apns_config()
    if not credentials_ready(config, body.environment):
        return _error(503, "push_not_enabled")
    if not _registration_allowed(user["id"]):
        return _error(429, "push_registration_rate_limited", {"Retry-After": "3600"})
    from src.repositories import push_devices_repo
    from src.repositories.push_devices_pg import DeviceCapExceeded

    repo = push_devices_repo()
    capabilities = sorted(KNOWN_CAPABILITIES.intersection(body.capabilities))
    try:
        registered = repo.register(
            user_id=user["id"],
            token_jti=revocable_credential_id(request),
            topic=config.topic,
            environment=body.environment,
            device_token=body.device_token,
            max_active=max_devices_per_user(),
            capabilities=capabilities,
            alert_level=body.alert_level,
        )
    except DeviceCapExceeded:
        return _error(409, "push_device_limit")
    log_safe(
        user_id=user["id"],
        action="push.device.register",
        resource=f"push_device:{registered['id']}",
        params={
            "environment": body.environment,
            "rebound": registered["rebound"],
            "generation": registered["binding_generation"],
            "alert_level": registered["alert_level"],
        },
    )
    return PushDeviceRegistered(
        id=registered["id"],
        registration_generation=registered["binding_generation"],
        capabilities=capabilities,
        alert_level=registered["alert_level"],
    )


@router.get("", response_model=PushDeviceList)
def list_push_devices(user: dict = Depends(require_person_credential)) -> PushDeviceList:
    """The caller's active push devices."""
    from src.repositories import push_devices_repo

    rows = push_devices_repo().list_for_user(user["id"])
    return PushDeviceList(
        devices=[
            PushDeviceItem(
                id=r["id"],
                environment=r["environment"],
                topic=r["topic"],
                registration_generation=r["binding_generation"],
                created_at=r["created_at"],
                last_seen_at=r["last_seen_at"],
                capabilities=r["capabilities"],
                alert_level=r["alert_level"],
            )
            for r in rows
        ]
    )


@router.delete("/{device_id}", status_code=204, responses={404: {"description": "push_device_not_found"}})
def remove_push_device(
    request: Request,
    device_id: str,
    registration_generation: int | None = Query(
        default=None,
        description="The device's current registration_generation, to remove it with a credential other than the one that registered it.",
    ),
    user: dict = Depends(require_person_credential),
):
    """Remove one of the caller's push devices.

    Allowed for the personal access token that registered the device, or for any of the caller's credentials that
    names the device's current registration_generation. A token that was replaced by a newer registration removes
    nothing. Another account's device answers 404.
    """
    from src.repositories import push_devices_repo

    removed = push_devices_repo().delete_for_user(
        user["id"],
        device_id,
        token_jti=revocable_credential_id(request),
        registration_generation=registration_generation,
    )
    if not removed:
        return _error(404, "push_device_not_found")
    log_safe(user_id=user["id"], action="push.device.remove", resource=f"push_device:{device_id}")
    return Response(status_code=204)


@opened_router.post("/opened", status_code=204, responses={404: {"description": "push_delivery_not_found"}})
def report_push_opened(request: Request, body: PushOpened, user: dict = Depends(require_user_pat)):
    """Report that the person opened one push notification.

    `delivery_id` is the one in the notification's payload. Counts only for the personal access token and the
    registration the notification was sent to; repeating it changes nothing. Any other delivery answers 404, as does
    every delivery while push notifications are switched off.
    """
    from src.repositories import push_deliveries_repo

    opened = apns_enabled() and push_deliveries_repo().mark_opened(
        body.delivery_id, user_id=user["id"], token_jti=revocable_credential_id(request)
    )
    if not opened:
        return _error(404, "push_delivery_not_found")
    return Response(status_code=204)
