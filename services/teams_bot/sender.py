from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from services.teams_bot.config import TeamsSettings, teams_settings
from services.teams_bot.secrets import teams_secret

logger = logging.getLogger(__name__)

BOT_FRAMEWORK_SCOPE = "https://api.botframework.com/.default"
SERVICE_URL_HOSTS: tuple[str, ...] = ("smba.trafficmanager.net",)
_TOKEN_REFRESH_MARGIN_SECONDS = 300


@dataclass(frozen=True)
class _CachedToken:
    identity: tuple[str, str, str]
    value: str
    expires_at: float


_token: _CachedToken | None = None
_token_lock = asyncio.Lock()


def _http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=15)


def allowed_service_url(service_url: str) -> bool:
    try:
        parts = urlsplit(service_url or "")
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and parts.hostname in SERVICE_URL_HOSTS
        and port in (None, 443)
        and not parts.username
        and not parts.password
        and not parts.query
        and not parts.fragment
    )


def token_url(settings: TeamsSettings) -> str:
    authority = settings.tenant_id if settings.app_type == "SingleTenant" else "botframework.com"
    return f"https://login.microsoftonline.com/{quote(authority, safe='')}/oauth2/v2.0/token"


def _identity(settings: TeamsSettings) -> tuple[str, str, str]:
    return (settings.app_id, settings.tenant_id, settings.app_type)


def forget_token() -> None:
    global _token
    _token = None


async def _access_token() -> str | None:
    global _token
    settings = teams_settings()
    password = await asyncio.to_thread(teams_secret, "app_password")
    if not settings.complete or not password:
        return None
    identity = _identity(settings)
    async with _token_lock:
        cached = _token
        if (
            cached
            and cached.identity == identity
            and cached.expires_at - time.monotonic() > _TOKEN_REFRESH_MARGIN_SECONDS
        ):
            return cached.value
        form = {
            "grant_type": "client_credentials",
            "client_id": settings.app_id,
            "client_secret": password,
            "scope": BOT_FRAMEWORK_SCOPE,
        }
        try:
            async with _http_client() as client:
                resp = await client.post(token_url(settings), data=form)
        except httpx.HTTPError as exc:
            logger.warning("Teams bot token request failed: %s", type(exc).__name__)
            return None
        if resp.status_code != 200:
            logger.warning("Teams bot token request was refused with HTTP %s", resp.status_code)
            return None
        try:
            data = resp.json()
            value = str(data["access_token"])
            lifetime = float(data.get("expires_in", 3600))
        except (ValueError, KeyError, TypeError):
            logger.warning("Teams bot token response could not be read")
            return None
        _token = _CachedToken(identity=identity, value=value, expires_at=time.monotonic() + lifetime)
        return value


async def send_activity(service_url: str, conversation_id: str, activity: dict[str, Any]) -> bool:
    if not allowed_service_url(service_url):
        logger.warning("Teams reply not sent: the service URL is not a Teams connector host")
        return False
    if not conversation_id:
        return False
    token = await _access_token()
    if token is None:
        logger.warning("Teams reply not sent: the bot has no usable app ID, tenant ID or app password")
        return False
    url = f"{service_url.rstrip('/')}/v3/conversations/{quote(conversation_id, safe='')}/activities"
    try:
        async with _http_client() as client:
            resp = await client.post(url, json=activity, headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError as exc:
        logger.warning("Teams reply failed: %s", type(exc).__name__)
        return False
    if resp.status_code in (401, 403):
        forget_token()
    if not resp.is_success:
        logger.warning("Teams reply was refused with HTTP %s", resp.status_code)
        return False
    return True


async def send_text(service_url: str, conversation_id: str, text: str) -> bool:
    return await send_activity(
        service_url, conversation_id, {"type": "message", "textFormat": "markdown", "text": text}
    )


async def send_typing(service_url: str, conversation_id: str) -> bool:
    return await send_activity(service_url, conversation_id, {"type": "typing"})
