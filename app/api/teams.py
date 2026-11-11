from __future__ import annotations

import asyncio
import hashlib
import json

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.auth.dependencies import require_session_token
from services.teams_bot import binding, events
from services.teams_bot.config import teams_enabled, teams_settings
from services.teams_bot.secrets import teams_secret
from services.teams_bot.sigverify import bot_framework_claims

router = APIRouter(prefix="/api/teams", tags=["teams"])


class TeamsBindPreview(BaseModel):
    """The Teams account a binding link would link to the signed-in Agnes account."""

    display_name: str | None


class TeamsBindBody(BaseModel):
    code: str


class TeamsBindResult(BaseModel):
    """The Teams account now linked to the signed-in Agnes account."""

    ok: bool
    display_name: str | None


class TeamsActivityAck(BaseModel):
    """The Teams activity was accepted; any reply is sent to Teams separately."""

    ok: bool


MAX_ACTIVITY_BYTES = 256 * 1024


async def _bounded_body(request: Request) -> bytes:
    declared = request.headers.get("Content-Length", "")
    if declared.isdigit() and int(declared) > MAX_ACTIVITY_BYTES:
        raise HTTPException(status_code=413, detail="activity_too_large")
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_ACTIVITY_BYTES:
            raise HTTPException(status_code=413, detail="activity_too_large")
    return bytes(body)


def _require_ready_to_reply() -> None:
    from src.repositories import teams_identities_repo

    teams_identities_repo()
    if teams_secret("app_password") is None:
        raise HTTPException(status_code=503, detail={"kind": "teams_bot_not_configured"})


def _audit_activity(payload: dict, accepted: bool) -> None:
    from src.audit_helpers import log_safe

    conversation = payload.get("conversation")
    conversation_id = conversation.get("id") if isinstance(conversation, dict) else None
    log_safe(
        user_id=None,
        action="teams.activity_received",
        resource="teams:conversation:" + hashlib.sha256(str(conversation_id or "").encode()).hexdigest()[:16],
        params={"activity_type": str(payload.get("type") or "")[:40], "handled": accepted},
        client_kind="teams",
    )


def _require_enabled() -> None:
    if not teams_enabled():
        raise HTTPException(status_code=404, detail={"kind": "teams_bot_disabled"})


@router.post("/bind/preview", response_model=TeamsBindPreview)
def preview_teams_bind(body: TeamsBindBody, user: dict = Depends(require_session_token)) -> TeamsBindPreview:
    """Show which Teams account a binding link from the Teams bot would link, without linking it."""
    _require_enabled()
    account = binding.peek_code(body.code[:128])
    if account is None:
        raise HTTPException(status_code=400, detail="invalid_or_expired_code")
    return TeamsBindPreview(display_name=account.display_name)


@router.post("/bind", response_model=TeamsBindResult, status_code=201)
def bind_teams(body: TeamsBindBody, user: dict = Depends(require_session_token)) -> TeamsBindResult:
    """Link the Teams account that asked for this binding link to the signed-in Agnes account."""
    _require_enabled()
    if len(body.code) > 128:
        raise HTTPException(status_code=400, detail="invalid_or_expired_code")
    account = binding.redeem_code(body.code, user["id"])
    if account is None:
        raise HTTPException(status_code=400, detail="invalid_or_expired_code")
    return TeamsBindResult(ok=True, display_name=account.display_name)


@router.post("/messages", response_model=TeamsActivityAck, status_code=202)
async def teams_messages(request: Request) -> TeamsActivityAck:
    """Receive a Microsoft Teams activity from the Bot Framework Connector, signed with a Bot Framework token."""
    _require_enabled()
    settings = teams_settings()
    if not settings.complete:
        raise HTTPException(status_code=503, detail={"kind": "teams_bot_not_configured"})
    body = await _bounded_body(request)
    try:
        payload = json.loads(body)
    except ValueError:
        raise HTTPException(status_code=400, detail="invalid_activity") from None
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="invalid_activity")
    channel_id = payload.get("channelId")
    claims = await bot_framework_claims(
        request.headers.get("Authorization"),
        settings.app_id,
        channel_id=channel_id if isinstance(channel_id, str) else "",
    )
    service_url = claims.get("serviceurl") if claims else None
    if not isinstance(service_url, str) or not service_url or service_url != payload.get("serviceUrl"):
        raise HTTPException(status_code=401, detail="bad_token")
    await asyncio.to_thread(_require_ready_to_reply)
    activity = events.parse_activity(payload)
    handled = activity is not None and events.handles(activity)
    await asyncio.to_thread(_audit_activity, payload, handled)
    if activity is not None and handled:
        events.schedule(events.dispatch_activity(activity, request.app))
    return TeamsActivityAck(ok=True)
