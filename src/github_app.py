from __future__ import annotations

import time
from datetime import datetime
from typing import Any

import httpx
import jwt

API_BASE = "https://api.github.com"
API_VERSION = "2022-11-28"
USER_AGENT = "agnes-git-broker"
JWT_BACKDATE_SECONDS = 60
JWT_TTL_SECONDS = 540

_TIMEOUT = httpx.Timeout(15.0)
_TRANSPORT: httpx.AsyncBaseTransport | None = None

AUTH_FAILED = "auth_failed"
NOT_INSTALLED = "not_installed"
REPO_NOT_INSTALLED = "repo_not_installed"
UNAVAILABLE = "unavailable"
REJECTED = "rejected"


class GitHubAppError(Exception):
    def __init__(self, code: str, status: int | None = None) -> None:
        super().__init__(f"GitHub App request failed: {code} ({status})")
        self.code = code
        self.status = status


def app_jwt(app_id: str, private_key: str, now: float | None = None) -> str:
    issued = int(time.time() if now is None else now)
    claims = {"iat": issued - JWT_BACKDATE_SECONDS, "exp": issued + JWT_TTL_SECONDS, "iss": app_id}
    return jwt.encode(claims, private_key, algorithm="RS256")


def _headers(app_id: str, private_key: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {app_jwt(app_id, private_key)}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": API_VERSION,
        "User-Agent": USER_AGENT,
    }


def _code_for(status: int, *, repo_scoped: bool) -> str:
    if status == 401:
        return AUTH_FAILED
    if status == 404:
        return NOT_INSTALLED
    if status == 422 and repo_scoped:
        return REPO_NOT_INSTALLED
    if status >= 500 or status == 429:
        return UNAVAILABLE
    return REJECTED


async def _request(method: str, path: str, app_id: str, private_key: str, *, json: Any = None) -> httpx.Response:
    try:
        async with httpx.AsyncClient(
            transport=_TRANSPORT, timeout=_TIMEOUT, follow_redirects=False, trust_env=False
        ) as client:
            return await client.request(method, f"{API_BASE}{path}", headers=_headers(app_id, private_key), json=json)
    except (httpx.HTTPError, OSError) as exc:
        raise GitHubAppError(UNAVAILABLE) from exc


def _json_object(resp: httpx.Response) -> dict[str, Any]:
    try:
        data = resp.json()
    except ValueError as exc:
        raise GitHubAppError(REJECTED, resp.status_code) from exc
    if not isinstance(data, dict):
        raise GitHubAppError(REJECTED, resp.status_code)
    return data


async def app_slug(app_id: str, private_key: str) -> str:
    resp = await _request("GET", "/app", app_id, private_key)
    if resp.status_code != 200:
        raise GitHubAppError(_code_for(resp.status_code, repo_scoped=False), resp.status_code)
    slug = _json_object(resp).get("slug")
    if not isinstance(slug, str) or not slug:
        raise GitHubAppError(REJECTED, resp.status_code)
    return slug


async def installation_account(app_id: str, private_key: str, installation_id: int) -> str:
    resp = await _request("GET", f"/app/installations/{installation_id}", app_id, private_key)
    if resp.status_code != 200:
        raise GitHubAppError(_code_for(resp.status_code, repo_scoped=False), resp.status_code)
    account = _json_object(resp).get("account")
    login = account.get("login") if isinstance(account, dict) else None
    if not isinstance(login, str) or not login:
        raise GitHubAppError(REJECTED, resp.status_code)
    return login


async def installation_token(
    app_id: str, private_key: str, installation_id: int, repo: str, permissions: dict[str, str]
) -> tuple[str, float]:
    resp = await _request(
        "POST",
        f"/app/installations/{installation_id}/access_tokens",
        app_id,
        private_key,
        json={"repositories": [repo], "permissions": permissions},
    )
    if resp.status_code != 201:
        raise GitHubAppError(_code_for(resp.status_code, repo_scoped=True), resp.status_code)
    data = _json_object(resp)
    token = data.get("token")
    expires_at = data.get("expires_at")
    if not isinstance(token, str) or not token or not isinstance(expires_at, str):
        raise GitHubAppError(REJECTED, resp.status_code)
    try:
        expires = datetime.fromisoformat(expires_at).timestamp()
    except ValueError as exc:
        raise GitHubAppError(REJECTED, resp.status_code) from exc
    return token, expires


def install_url(slug: str) -> str:
    return f"https://github.com/apps/{slug}/installations/new"
