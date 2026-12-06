from __future__ import annotations

import base64
import contextlib
import json
import logging
import math
import re
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import Any
from urllib.parse import urlencode, urljoin, urlsplit

import httpx

from src.knowledge_import import settings
from src.net.ssrf_safe_client import SSRFRejected, build_client

API_HOST = "api.atlassian.com"
TIMEOUT_SECONDS = 20.0
MAX_RESPONSE_BYTES = 4 << 20
MAX_ATTEMPTS = 5
BACKOFF_BASE_SECONDS = 1.0
BACKOFF_CAP_SECONDS = 15.0
INLINE_WAIT_CAP_SECONDS = 30.0
INLINE_WAIT_BUDGET_SECONDS = 90.0
DEFAULT_RETRY_AFTER_SECONDS = 30.0
MAX_RETRY_AFTER_SECONDS = 30 * 86400.0
MAX_LINK_CHARS = 4096
API_PREFIXES = ("/api/v2/", "/rest/api/")
for _noisy in ("httpx", "httpcore"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)

DOWNLOAD_TIMEOUT_SECONDS = 60.0
DOWNLOAD_CHUNK_BYTES = 1 << 16
MAX_REDIRECTS = 5
REDIRECT_STATUSES = (301, 302, 303, 307, 308)
ATLASSIAN_SUFFIXES = (".atlassian.net", ".atlassian.com")
RATE_LIMIT_HEADERS = (
    "retry-after",
    "x-ratelimit-limit",
    "x-ratelimit-remaining",
    "x-ratelimit-reset",
    "x-ratelimit-nearlimit",
    "ratelimit-reason",
)

_CLOUD_ID = re.compile(r"^[A-Za-z0-9-]{1,64}$")
_SAFE_HEADER_VALUE = re.compile(r"^[A-Za-z0-9 .:,+/_-]{1,64}$")
_ESCAPES = ("%2e", "%2f", "%5c", "%00")


@dataclass(frozen=True)
class Page:
    data: Any
    next: str | None
    next_rejected: bool


class ConfluenceError(Exception):
    def __init__(
        self, code: str, status: int | None = None, retry_after: float | None = None, *, transport: bool = False
    ) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
        self.retry_after = retry_after
        self.transport = transport
        self.raised_at = time.time()


def api_base(*, auth_kind: str | None, cloud_id: str | None, site_url: str | None) -> str:
    if auth_kind == "oauth":
        if not cloud_id or not _CLOUD_ID.fullmatch(cloud_id):
            raise ConfluenceError("bad_connection")
        return f"https://{API_HOST}/ex/confluence/{cloud_id}/wiki"
    host = settings.site_host(site_url or "")
    if host is None:
        raise ConfluenceError("bad_connection")
    return f"https://{host}/wiki"


def basic_header(email: str, api_token: str) -> str:
    return "Basic " + base64.b64encode(f"{email}:{api_token}".encode()).decode()


def _send(
    url: str, headers: dict[str, str], *, client: httpx.Client | None = None
) -> tuple[int, dict[str, str], bytes]:
    try:
        with contextlib.ExitStack() as stack:
            if client is None:
                client = stack.enter_context(
                    build_client(timeout=TIMEOUT_SECONDS, follow_redirects=False, https_only=True)
                )
            response = stack.enter_context(client.stream("GET", url, headers=headers, timeout=TIMEOUT_SECONDS))
            declared = response.headers.get("content-length")
            if declared is not None and declared.isdigit() and int(declared) > MAX_RESPONSE_BYTES:
                raise ConfluenceError("response_too_large")
            buffer = bytearray()
            for chunk in response.iter_bytes():
                buffer.extend(chunk)
                if len(buffer) > MAX_RESPONSE_BYTES:
                    raise ConfluenceError("response_too_large")
            return response.status_code, {k.lower(): v for k, v in response.headers.items()}, bytes(buffer)
    except ConfluenceError:
        raise
    except SSRFRejected:
        raise ConfluenceError("unreachable") from None
    except httpx.HTTPError:
        raise ConfluenceError("unreachable", transport=True) from None


@contextlib.contextmanager
def _stream(
    url: str, headers: dict[str, str], *, client: httpx.Client | None = None
) -> Iterator[tuple[int, dict[str, str], Iterator[bytes]]]:
    try:
        with contextlib.ExitStack() as stack:
            if client is None:
                client = stack.enter_context(
                    build_client(timeout=DOWNLOAD_TIMEOUT_SECONDS, follow_redirects=False, https_only=True)
                )
            response = stack.enter_context(client.stream("GET", url, headers=headers, timeout=DOWNLOAD_TIMEOUT_SECONDS))
            yield (
                response.status_code,
                {k.lower(): v for k, v in response.headers.items()},
                response.iter_bytes(DOWNLOAD_CHUNK_BYTES),
            )
    except SSRFRejected:
        raise ConfluenceError("unreachable") from None
    except httpx.HTTPError:
        raise ConfluenceError("unreachable", transport=True) from None


def _retry_after(headers: dict[str, str]) -> float:
    raw = headers.get("retry-after")
    seconds = DEFAULT_RETRY_AFTER_SECONDS
    if raw:
        text = raw.strip()
        try:
            seconds = float(text)
        except ValueError:
            try:
                moment = parsedate_to_datetime(text)
                if moment.tzinfo is None:
                    moment = moment.replace(tzinfo=UTC)
                seconds = (moment - datetime.now(UTC)).total_seconds()
            except (TypeError, ValueError):
                seconds = DEFAULT_RETRY_AFTER_SECONDS
    if math.isnan(seconds):
        seconds = DEFAULT_RETRY_AFTER_SECONDS
    return min(max(seconds, 1.0), MAX_RETRY_AFTER_SECONDS)


class ConfluenceClient:
    def __init__(
        self,
        *,
        base: str,
        authorization: Callable[[], str],
        refresh: Callable[[], str] | None = None,
        guard: Callable[[], None] | None = None,
        sleep: Callable[[float], None] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        parts = urlsplit(base)
        if (
            parts.scheme != "https"
            or parts.username is not None
            or parts.password is not None
            or parts.port not in (None, 443)
            or not parts.hostname
        ):
            raise ConfluenceError("bad_connection")
        self._base = base.rstrip("/")
        self._host = parts.hostname.lower()
        self._path = parts.path.rstrip("/")
        self._authorization = authorization
        self._refresh = refresh
        self._guard = guard
        self._sleep = sleep or time.sleep
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._local = threading.local()
        self._pause_until = float("-inf")
        self.requests = 0
        self.throttled = 0
        self.rate_limit: dict[str, str] = {}
        self._spent: dict[str, float] = {"request_seconds": 0.0, "download_seconds": 0.0, "wait_seconds": 0.0}
        self._downloaded = 0
        self._pool: dict[tuple[str, str, int], httpx.Client] = {}
        self._closed = False

    def _connection(self, url: str) -> httpx.Client | None:
        origin = self._origin(url)
        with self._lock:
            if self._closed:
                return None
            found = self._pool.get(origin)
            if found is None:
                found = build_client(timeout=TIMEOUT_SECONDS, follow_redirects=False, https_only=True)
                found.cookies = CookieJar(policy=DefaultCookiePolicy(allowed_domains=[]))
                self._pool[origin] = found
            return found

    def _reusable(self, url: str) -> httpx.Client | None:
        with self._lock:
            return self._pool.get(self._origin(url))

    def close(self) -> None:
        with self._lock:
            self._closed = True
            pooled = list(self._pool.values())
            self._pool.clear()
        for each in pooled:
            each.close()

    def target(self, path: str, params: dict[str, Any] | None = None) -> str:
        query = urlencode({k: v for k, v in (params or {}).items() if v is not None})
        return self._checked(path, query)

    def _checked(self, path: str, query: str) -> str:
        lowered = path.lower()
        if (
            not path.startswith(API_PREFIXES)
            or any(token in lowered for token in _ESCAPES)
            or any(segment in (".", "..") for segment in path.split("/"))
            or any(ord(char) < 32 or char in "\\@" for char in path + query)
        ):
            raise ConfluenceError("bad_link")
        return f"{path}?{query}" if query else path

    def normalise_next(self, link: Any) -> str:
        if not isinstance(link, str) or not link or len(link) > MAX_LINK_CHARS or link.startswith("//"):
            raise ConfluenceError("bad_link")
        try:
            parts = urlsplit(link)
            port = parts.port
        except ValueError:
            raise ConfluenceError("bad_link") from None
        if parts.fragment:
            raise ConfluenceError("bad_link")
        path = parts.path
        if parts.scheme or parts.netloc:
            if (
                parts.scheme != "https"
                or parts.username is not None
                or parts.password is not None
                or port not in (None, 443)
                or (parts.hostname or "").lower() != self._host
                or not path.startswith(self._path + "/")
            ):
                raise ConfluenceError("bad_link")
            path = path[len(self._path) :]
        elif path.startswith("/wiki/"):
            path = path[len("/wiki") :]
        return self._checked(path, parts.query)

    def get(self, target: str) -> Page:
        data = self._request(self._base + self.normalise_next(target))
        links = data.get("_links") if isinstance(data, dict) else None
        link = links.get("next") if isinstance(links, dict) else None
        if not link:
            return Page(data, None, False)
        try:
            return Page(data, self.normalise_next(link), False)
        except ConfluenceError:
            return Page(data, None, True)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {"requests": self.requests, "rate_limit": dict(self.rate_limit)}

    def timings(self) -> dict[str, Any]:
        with self._lock:
            return {**self._spent, "download_bytes": self._downloaded}

    def _napped(self) -> float:
        return float(getattr(self._local, "napped", 0.0))

    def _nap(self, seconds: float) -> None:
        started = self._clock()
        try:
            self._sleep(seconds)
        finally:
            slept = max(0.0, self._clock() - started)
            self._local.napped = self._napped() + slept
            with self._lock:
                self._spent["wait_seconds"] += slept

    def _took(self, name: str, started: float, napped: float, size: int = 0) -> None:
        spent = max(0.0, self._clock() - started - (self._napped() - napped))
        with self._lock:
            self._spent[name] += spent
            self._downloaded += size

    def _record(self, headers: dict[str, str]) -> None:
        with self._lock:
            for name in RATE_LIMIT_HEADERS:
                value = headers.get(name)
                if value is not None and _SAFE_HEADER_VALUE.fullmatch(value.strip()):
                    self.rate_limit[name] = value.strip()

    def _count(self) -> None:
        with self._lock:
            self.requests += 1

    def _await_pause(self) -> None:
        while True:
            with self._lock:
                until = self._pause_until
            if until <= getattr(self._local, "cleared", float("-inf")):
                return
            remaining = until - self._clock()
            if remaining <= 0:
                return
            if remaining > INLINE_WAIT_CAP_SECONDS:
                raise ConfluenceError("rate_limited", 429, retry_after=remaining)
            self._nap(remaining)
            self._local.cleared = until

    def pause_remaining(self) -> float:
        with self._lock:
            until = self._pause_until
        return max(0.0, until - self._clock())

    def _throttle(self, delay: float) -> float:
        until = self._clock() + delay
        with self._lock:
            self.throttled += 1
            self._pause_until = max(self._pause_until, until)
        return until

    def _rest(self, delay: float, until: float) -> None:
        self._nap(delay)
        self._local.cleared = until

    def _back_off(self, failures: int) -> int:
        failures += 1
        if failures >= MAX_ATTEMPTS:
            raise ConfluenceError("unreachable") from None
        self._nap(min(BACKOFF_CAP_SECONDS, BACKOFF_BASE_SECONDS * 2 ** (failures - 1)))
        return failures

    def _request(self, url: str) -> Any:
        authorization = self._authorization()
        refreshed = False
        waited = 0.0
        failures = 0
        while True:
            self._await_pause()
            if self._guard is not None:
                self._guard()
            self._count()
            started = self._clock()
            sent: tuple[int, dict[str, str], bytes] | None = None
            try:
                sent = _send(
                    url,
                    {"Authorization": authorization, "Accept": "application/json"},
                    client=self._connection(url),
                )
            except ConfluenceError as exc:
                if not exc.transport:
                    raise
            finally:
                self._took("request_seconds", started, self._napped())
            if sent is None:
                failures = self._back_off(failures)
                continue
            status, headers, raw = sent
            self._record(headers)
            if 300 <= status < 400:
                raise ConfluenceError("redirect_refused", status)
            if status == 429:
                delay = _retry_after(headers)
                until = self._throttle(delay)
                if delay > INLINE_WAIT_CAP_SECONDS or waited + delay > INLINE_WAIT_BUDGET_SECONDS:
                    raise ConfluenceError("rate_limited", status, retry_after=delay)
                self._rest(delay, until)
                waited += delay
                continue
            if status >= 500:
                failures += 1
                if failures >= MAX_ATTEMPTS:
                    raise ConfluenceError("upstream_error", status)
                self._nap(min(BACKOFF_CAP_SECONDS, BACKOFF_BASE_SECONDS * 2 ** (failures - 1)))
                continue
            if status == 401:
                if self._refresh is not None and not refreshed:
                    refreshed = True
                    if self._guard is not None:
                        self._guard()
                    authorization = self._refresh()
                    continue
                raise ConfluenceError("unauthorized", status)
            if status == 403:
                raise ConfluenceError("forbidden", status)
            if status == 404:
                raise ConfluenceError("not_found", status)
            if status != 200:
                raise ConfluenceError("rejected", status)
            try:
                return json.loads(raw)
            except ValueError:
                raise ConfluenceError("bad_response", status) from None

    def _origin(self, url: str) -> tuple[str, str, int]:
        parts = urlsplit(url)
        return parts.scheme, (parts.hostname or "").lower(), parts.port or 443

    def _redirect_target(self, current: str, location: str | None) -> str:
        if not location or len(location) > MAX_LINK_CHARS or any(ord(ch) < 32 for ch in location):
            raise ConfluenceError("redirect_refused")
        try:
            target = urljoin(current, location)
            parts = urlsplit(target)
            port = parts.port
        except ValueError:
            raise ConfluenceError("redirect_refused") from None
        host = (parts.hostname or "").lower()
        if (
            parts.scheme != "https"
            or parts.username is not None
            or parts.password is not None
            or port not in (None, 443)
            or not host
            or not (host == self._host or host.endswith(ATLASSIAN_SUFFIXES))
        ):
            raise ConfluenceError("redirect_refused")
        return target

    def download(self, path: str, params: dict[str, Any], write: Callable[[bytes], None], *, max_bytes: int) -> int:
        url = self._base + self.target(path, params)
        base_origin = self._origin(self._base)
        authorization = self._authorization()
        refreshed = False
        hops = 0
        waited = 0.0
        failures = 0
        while True:
            self._await_pause()
            if self._guard is not None:
                self._guard()
            self._count()
            same = self._origin(url) == base_origin
            headers = {"Authorization": authorization} if same else {}
            started = self._clock()
            napped = self._napped()
            got = 0
            dropped = False
            try:
                with _stream(url, headers, client=self._reusable(url)) as (
                    status,
                    response_headers,
                    chunks,
                ):
                    self._record(response_headers)
                    if status in REDIRECT_STATUSES:
                        hops += 1
                        if hops > MAX_REDIRECTS:
                            raise ConfluenceError("redirect_refused", status)
                        url = self._redirect_target(url, response_headers.get("location"))
                        continue
                    if status == 200:
                        declared = response_headers.get("content-length")
                        if declared is not None and declared.isdigit() and int(declared) > max_bytes:
                            raise ConfluenceError("file_too_large", status)
                        size = 0
                        for chunk in chunks:
                            size += len(chunk)
                            got = size
                            if size > max_bytes:
                                raise ConfluenceError("file_too_large", status)
                            write(chunk)
                        return size
                    if status == 429:
                        delay = _retry_after(response_headers)
                        until = self._throttle(delay)
                        if delay > INLINE_WAIT_CAP_SECONDS or waited + delay > INLINE_WAIT_BUDGET_SECONDS:
                            raise ConfluenceError("rate_limited", status, retry_after=delay)
                        self._rest(delay, until)
                        waited += delay
                        continue
                    if status >= 500:
                        failures += 1
                        if failures >= MAX_ATTEMPTS:
                            raise ConfluenceError("upstream_error", status)
                        self._nap(min(BACKOFF_CAP_SECONDS, BACKOFF_BASE_SECONDS * 2 ** (failures - 1)))
                        continue
                    if status == 401 and same:
                        if self._refresh is not None and not refreshed:
                            refreshed = True
                            authorization = self._refresh()
                            continue
                        raise ConfluenceError("unauthorized", status)
                    if status == 403:
                        raise ConfluenceError("forbidden", status)
                    if status == 404:
                        raise ConfluenceError("not_found", status)
                    raise ConfluenceError("rejected", status)
            except ConfluenceError as exc:
                if not exc.transport or got:
                    raise
                dropped = True
            finally:
                self._took("download_seconds", started, napped, got)
            if dropped:
                failures = self._back_off(failures)
