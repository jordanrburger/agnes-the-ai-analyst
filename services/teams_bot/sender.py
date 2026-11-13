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


async def _connector_request(
    method: str, service_url: str, path: str, payload: dict[str, Any] | None = None
) -> httpx.Response | None:
    if not allowed_service_url(service_url):
        logger.warning("Teams connector call skipped: the service URL is not a Teams connector host")
        return None
    token = await _access_token()
    if token is None:
        logger.warning("Teams connector call skipped: the bot has no usable app ID, tenant ID or app password")
        return None
    url = f"{service_url.rstrip('/')}{path}"
    try:
        async with _http_client() as client:
            resp = await client.request(method, url, json=payload, headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError as exc:
        logger.warning("Teams connector call failed: %s", type(exc).__name__)
        return None
    if resp.status_code in (401, 403):
        forget_token()
    if not resp.is_success:
        logger.warning("Teams connector refused the call with HTTP %s", resp.status_code)
        return None
    return resp


def _activities_path(conversation_id: str, activity_id: str = "") -> str:
    path = f"/v3/conversations/{quote(conversation_id, safe='')}/activities"
    return f"{path}/{quote(activity_id, safe='')}" if activity_id else path


async def send_activity(service_url: str, conversation_id: str, activity: dict[str, Any]) -> bool:
    if not conversation_id:
        return False
    return await _connector_request("POST", service_url, _activities_path(conversation_id), activity) is not None


async def post_activity(service_url: str, conversation_id: str, activity: dict[str, Any]) -> str | None:
    if not conversation_id:
        return None
    resp = await _connector_request("POST", service_url, _activities_path(conversation_id), activity)
    if resp is None:
        return None
    try:
        activity_id = resp.json().get("id")
    except (ValueError, AttributeError):
        logger.warning("Teams accepted a message but returned no readable activity ID")
        return None
    return activity_id if isinstance(activity_id, str) and activity_id else None


async def update_activity(service_url: str, conversation_id: str, activity_id: str, activity: dict[str, Any]) -> bool:
    if not (conversation_id and activity_id):
        return False
    path = _activities_path(conversation_id, activity_id)
    return await _connector_request("PUT", service_url, path, {**activity, "id": activity_id}) is not None


async def delete_activity(service_url: str, conversation_id: str, activity_id: str) -> bool:
    if not (conversation_id and activity_id):
        return False
    return await _connector_request("DELETE", service_url, _activities_path(conversation_id, activity_id)) is not None


async def member_name(service_url: str, conversation_id: str, member_id: str) -> str | None:
    if not (conversation_id and member_id):
        return None
    path = f"/v3/conversations/{quote(conversation_id, safe='')}/members/{quote(member_id, safe='')}"
    resp = await _connector_request("GET", service_url, path)
    if resp is None:
        return None
    try:
        name = resp.json().get("name")
    except (ValueError, AttributeError):
        logger.warning("Teams member lookup returned a response that could not be read")
        return None
    return name.strip() if isinstance(name, str) else ""


def text_activity(text: str) -> dict[str, Any]:
    return {"type": "message", "textFormat": "markdown", "text": text}


async def send_text(service_url: str, conversation_id: str, text: str) -> bool:
    return await send_activity(service_url, conversation_id, text_activity(text))


async def send_typing(service_url: str, conversation_id: str) -> bool:
    return await send_activity(service_url, conversation_id, {"type": "typing"})


async def open_personal_chat(service_url: str, tenant_id: str, bot_id: str, member_id: str) -> str | None:
    if not (tenant_id and bot_id and member_id):
        return None
    payload = {
        "isGroup": False,
        "bot": {"id": bot_id},
        "members": [{"id": member_id}],
        "tenantId": tenant_id,
        "channelData": {"tenant": {"id": tenant_id}},
    }
    resp = await _connector_request("POST", service_url, "/v3/conversations", payload)
    if resp is None:
        return None
    try:
        conversation_id = resp.json().get("id")
    except (ValueError, AttributeError):
        logger.warning("Teams returned a personal chat that could not be read")
        return None
    return conversation_id if isinstance(conversation_id, str) and conversation_id else None
