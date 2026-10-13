from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol, Self
from urllib.parse import urlsplit

import httpx

from connectors.sharepoint import graph_client
from connectors.sharepoint.graph_client import SharePointGraphError
from connectors.sharepoint.settings import SharePointSettings

GRAPH_HOST = "graph.microsoft.com"
SHAREPOINT_HOST_SUFFIX = ".sharepoint.com"
MAX_ATTEMPTS = 8
MAX_SINGLE_WAIT_S = 300.0
TOKEN_REFRESH_MARGIN_S = 300.0
TOKEN_TTL_S = 3600.0
REQUEST_TIMEOUT_S = 120.0
_RETRY_STATUS = frozenset({500, 502, 504})
_THROTTLE_STATUS = frozenset({429, 503})


class Limiter(Protocol):
    async def acquire(self, units: int) -> None: ...

    def on_throttle(self, retry_after_s: float) -> None: ...


class UnlimitedLimiter:
    async def acquire(self, units: int) -> None:
        return None

    def on_throttle(self, retry_after_s: float) -> None:
        return None


class HostNotAllowed(SharePointGraphError):
    pass


def sharepoint_host(web_url: str) -> str:
    parts = urlsplit(web_url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host.endswith(SHAREPOINT_HOST_SUFFIX):
        raise HostNotAllowed(f"not a SharePoint Online host: {host or web_url!r}")
    return host


def retry_after_seconds(headers: httpx.Headers, attempt: int) -> float:
    raw = headers.get("Retry-After", "")
    try:
        wait = float(raw)
    except ValueError:
        wait = min(2.0**attempt, 60.0)
    return max(0.0, min(wait, MAX_SINGLE_WAIT_S))


@dataclass
class HttpStats:
    requests: int = 0
    throttled: int = 0
    retried: int = 0
    units: int = 0
    by_status: dict[int, int] = field(default_factory=dict)


@dataclass
class _Token:
    value: str
    expires_at: float


class AccessHttp:
    def __init__(
        self,
        settings: SharePointSettings,
        *,
        limiter: Limiter | None = None,
        cost: Callable[[str, str], int] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
        allowed_sharepoint_host: str | None = None,
    ) -> None:
        self._settings = settings
        self._limiter: Limiter = limiter or UnlimitedLimiter()
        self._cost = cost or (lambda _method, _url: 1)
        self._client = httpx.AsyncClient(transport=transport, timeout=REQUEST_TIMEOUT_S)
        self._sleep = sleep
        self._clock = clock
        self._tokens: dict[str, _Token] = {}
        self._token_lock = asyncio.Lock()
        self._sharepoint_host = allowed_sharepoint_host
        self.stats = HttpStats()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def charge(self, units: int) -> None:
        await self._limiter.acquire(units)
        self.stats.units += units

    def report_throttle(self, retry_after_s: float) -> None:
        self.stats.throttled += 1
        self._limiter.on_throttle(retry_after_s)

    async def pause(self, seconds: float) -> None:
        await self._sleep(seconds)

    def allow_sharepoint_host(self, web_url: str) -> str:
        host = sharepoint_host(web_url)
        if self._sharepoint_host is None:
            self._sharepoint_host = host
        elif self._sharepoint_host != host:
            raise HostNotAllowed(f"SharePoint host {host} differs from {self._sharepoint_host}")
        return host

    def _audience(self, url: str) -> str:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        if parts.scheme != "https":
            raise HostNotAllowed(f"refusing a non-https URL: {url}")
        if parts.port not in (None, 443) or parts.username or parts.password:
            raise HostNotAllowed(f"refusing a request to {host} with a port or credentials in the URL")
        if host == GRAPH_HOST:
            return graph_client.GRAPH_SCOPE
        if self._sharepoint_host is not None and host == self._sharepoint_host:
            return f"https://{host}/.default"
        raise HostNotAllowed(f"refusing a request to {host}")

    async def _token(self, scope: str, *, force: bool = False) -> str:
        async with self._token_lock:
            cached = self._tokens.get(scope)
            if cached and not force and cached.expires_at - TOKEN_REFRESH_MARGIN_S > self._clock():
                return cached.value
            if scope != graph_client.GRAPH_SCOPE and not self._settings.private_key:
                raise SharePointGraphError("SharePoint REST needs a certificate credential", status_code=None)
            value = await graph_client.get_app_token(
                self._settings.tenant_id,
                self._settings.client_id,
                self._settings.private_key,
                client_secret=self._settings.client_secret,
                scope=scope,
            )
            self._tokens[scope] = _Token(value, self._clock() + TOKEN_TTL_S)
            return value

    async def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        json: Any = None,
        params: dict[str, Any] | None = None,
    ) -> httpx.Response:
        scope = self._audience(url)
        refreshed = False
        last: httpx.Response | None = None
        for attempt in range(MAX_ATTEMPTS):
            await self._limiter.acquire(self._cost(method, url))
            token = await self._token(scope)
            try:
                resp = await self._client.request(
                    method,
                    url,
                    headers={**(headers or {}), "Authorization": f"Bearer {token}"},
                    json=json,
                    params=params,
                )
            except httpx.HTTPError as exc:
                if attempt + 1 >= MAX_ATTEMPTS:
                    raise SharePointGraphError(
                        f"{method} {urlsplit(url).path} failed: {type(exc).__name__}", status_code=None
                    ) from exc
                self.stats.retried += 1
                await self._sleep(min(2.0**attempt, 60.0) + random.random())
                continue
            self.stats.requests += 1
            self.stats.units += self._cost(method, url)
            self.stats.by_status[resp.status_code] = self.stats.by_status.get(resp.status_code, 0) + 1
            last = resp
            if resp.status_code == 401 and not refreshed:
                refreshed = True
                await self._token(scope, force=True)
                continue
            if resp.status_code in _THROTTLE_STATUS:
                wait = retry_after_seconds(resp.headers, attempt)
                self.stats.throttled += 1
                self._limiter.on_throttle(wait)
                await self._sleep(wait)
                continue
            if resp.status_code in _RETRY_STATUS:
                self.stats.retried += 1
                await self._sleep(min(2.0**attempt, 60.0) + random.random())
                continue
            return resp
        assert last is not None
        return last

    async def get_json(
        self, url: str, *, headers: dict[str, str] | None = None, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        resp = await self.request("GET", url, headers=headers, params=params)
        if resp.status_code != 200:
            raise SharePointGraphError(
                f"GET {urlsplit(url).path} failed: HTTP {resp.status_code}", status_code=resp.status_code
            )
        body: dict[str, Any] = resp.json()
        return body

    async def get_all(self, url: str, *, headers: dict[str, str] | None = None) -> list[dict[str, Any]]:
        values: list[dict[str, Any]] = []
        next_url: str | None = url
        while next_url:
            page = await self.get_json(next_url, headers=headers)
            values.extend(page.get("value") or [])
            next_url = page.get("@odata.nextLink")
        return values
