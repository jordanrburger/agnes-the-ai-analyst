from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx

from src.net.ssrf_safe_client import SSRFRejected, build_client

AUTH_URL = "https://auth.atlassian.com/authorize"
TOKEN_URL = "https://auth.atlassian.com/oauth/token"
RESOURCES_URL = "https://api.atlassian.com/oauth/token/accessible-resources"
ME_URL = "https://api.atlassian.com/me"

SCOPES = (
    "read:space:confluence",
    "read:space.permission:confluence",
    "read:page:confluence",
    "read:blogpost:confluence",
    "read:comment:confluence",
    "read:attachment:confluence",
    "read:label:confluence",
    "read:content-details:confluence",
    "read:content.metadata:confluence",
    "read:content.restriction:confluence",
    "read:content.property:confluence",
    "read:user:confluence",
    "read:group:confluence",
    "read:email-address:confluence",
    "read:folder:confluence",
    "read:whiteboard:confluence",
    "read:database:confluence",
    "read:embed:confluence",
    "read:hierarchical-content:confluence",
    "read:me",
    "offline_access",
)

TIMEOUT_SECONDS = 15.0
MAX_RESPONSE_BYTES = 1 << 20


class AtlassianError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class TokenSet:
    access_token: str
    refresh_token: str | None
    expires_at: datetime | None
    scopes: str | None


def authorize_url(*, client_id: str, redirect_uri: str, state: str) -> str:
    query = urlencode(
        {
            "audience": "api.atlassian.com",
            "client_id": client_id,
            "scope": " ".join(SCOPES),
            "redirect_uri": redirect_uri,
            "state": state,
            "response_type": "code",
            "prompt": "consent",
        }
    )
    return f"{AUTH_URL}?{query}"


def normalise_scopes(scopes: str | None) -> str | None:
    if not scopes:
        return None
    return " ".join(sorted(set(scopes.split())))


def _send(method: str, url: str, *, headers: dict[str, str], body: dict[str, Any] | None = None) -> tuple[int, bytes]:
    try:
        with (
            build_client(timeout=TIMEOUT_SECONDS, follow_redirects=False, https_only=True) as client,
            client.stream(method, url, headers=headers, json=body) as response,
        ):
            buffer = bytearray()
            for chunk in response.iter_bytes():
                buffer.extend(chunk)
                if len(buffer) > MAX_RESPONSE_BYTES:
                    raise AtlassianError("response_too_large")
            return response.status_code, bytes(buffer)
    except AtlassianError:
        raise
    except (httpx.HTTPError, SSRFRejected):
        raise AtlassianError("unreachable") from None


def _json(raw: bytes) -> dict[str, Any] | list[Any] | None:
    try:
        return json.loads(raw)
    except ValueError:
        return None


def _call(method: str, url: str, *, headers: dict[str, str], body: dict[str, Any] | None = None) -> Any:
    status, raw = _send(method, url, headers={"Accept": "application/json", **headers}, body=body)
    parsed = _json(raw)
    if status == 200 and parsed is not None:
        return parsed
    if isinstance(parsed, dict) and parsed.get("error") == "invalid_grant":
        raise AtlassianError("invalid_grant")
    if status in (401, 403):
        raise AtlassianError("unauthorized")
    if status == 429:
        raise AtlassianError("rate_limited")
    if status >= 500:
        raise AtlassianError("upstream_error")
    if status == 200:
        raise AtlassianError("bad_response")
    raise AtlassianError("rejected")


def _token_set(data: Any) -> TokenSet:
    if not isinstance(data, dict) or not isinstance(data.get("access_token"), str) or not data["access_token"]:
        raise AtlassianError("bad_response")
    expires_in = data.get("expires_in")
    expires_at = None
    if isinstance(expires_in, (int, float)) and not isinstance(expires_in, bool) and expires_in > 0:
        expires_at = datetime.now(UTC) + timedelta(seconds=int(expires_in))
    refresh = data.get("refresh_token")
    scope = data.get("scope")
    return TokenSet(
        access_token=data["access_token"],
        refresh_token=refresh if isinstance(refresh, str) and refresh else None,
        expires_at=expires_at,
        scopes=normalise_scopes(scope if isinstance(scope, str) else None),
    )


def exchange_code(*, client_id: str, client_secret: str, code: str, redirect_uri: str) -> TokenSet:
    data = _call(
        "POST",
        TOKEN_URL,
        headers={},
        body={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
            "redirect_uri": redirect_uri,
        },
    )
    return _token_set(data)


def refresh_tokens(*, client_id: str, client_secret: str, refresh_token: str) -> TokenSet:
    data = _call(
        "POST",
        TOKEN_URL,
        headers={},
        body={
            "grant_type": "refresh_token",
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
        },
    )
    return _token_set(data)


def accessible_resources(access_token: str) -> list[dict[str, str]]:
    data = _call("GET", RESOURCES_URL, headers={"Authorization": f"Bearer {access_token}"})
    if not isinstance(data, list):
        raise AtlassianError("bad_response")
    out = []
    for item in data:
        if isinstance(item, dict) and isinstance(item.get("id"), str) and isinstance(item.get("url"), str):
            out.append({"id": item["id"], "url": item["url"], "name": str(item.get("name") or "")})
    return out


def me(access_token: str) -> dict[str, str | None]:
    data = _call("GET", ME_URL, headers={"Authorization": f"Bearer {access_token}"})
    if not isinstance(data, dict) or not isinstance(data.get("account_id"), str) or not data["account_id"]:
        raise AtlassianError("identity_unverified")
    label = data.get("email") or data.get("name")
    return {"account_id": data["account_id"], "label": label if isinstance(label, str) else None}


def _basic(email: str, api_token: str) -> str:
    return "Basic " + base64.b64encode(f"{email}:{api_token}".encode()).decode()


def verify_api_token(site: str, email: str, api_token: str) -> dict[str, str | None]:
    data = _call(
        "GET", f"https://{site}/wiki/rest/api/user/current", headers={"Authorization": _basic(email, api_token)}
    )
    account_id = data.get("accountId") if isinstance(data, dict) else None
    return {"account_id": account_id if isinstance(account_id, str) and account_id else None}


def tenant_cloud_id(site: str) -> str | None:
    try:
        data = _call("GET", f"https://{site}/_edge/tenant_info", headers={})
    except AtlassianError:
        return None
    cloud_id = data.get("cloudId") if isinstance(data, dict) else None
    return cloud_id if isinstance(cloud_id, str) and cloud_id else None
