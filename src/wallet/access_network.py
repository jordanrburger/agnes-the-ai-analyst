from __future__ import annotations

import base64
import json
import logging
from collections.abc import AsyncIterator, Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, quote_plus

import httpx

from src.net.ssrf_safe_client import SSRFGuardAsyncTransport, SSRFRejected

CREDENTIAL_REMOVED = "[credential removed]"
MIN_SECRET_CHARS = 8

_TRANSPORT_LOGGERS = ("httpx", "httpcore", "h11", "h2", "hpack")
_CONTAINED_LOGGERS = ("mcp", *_TRANSPORT_LOGGERS, "anyio", "app", "src", "connectors")
_KEPT_ID_FIELDS = frozenset({"request_id", "access_id", "usage_id", "purchase_id", "credential_id", "replica"})
_STANDARD_RECORD_FIELDS = frozenset(logging.LogRecord("", logging.INFO, "", 0, "", None, None).__dict__) | {
    "message",
    "asctime",
    "taskName",
}
_PROCESSED_MARK = "_wallet_contained"


class DestinationRefused(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class ResponseTooLarge(Exception):
    def __init__(self) -> None:
        super().__init__("response_too_large")


@dataclass(frozen=True)
class PinnedConnection:
    endpoint: str
    token: str = field(repr=False)
    timeout_s: float
    max_receive_bytes: int


@dataclass
class CredentialScope:
    secrets: list[str] = field(default_factory=list, repr=False)

    def add(self, secret: str | None) -> None:
        if secret and secret not in self.secrets:
            self.secrets.append(secret)


_SCOPE: ContextVar[CredentialScope | None] = ContextVar("wallet_credential_scope", default=None)


def _secret_forms(secret: str) -> set[str]:
    forms = {secret, quote(secret, safe=""), quote_plus(secret), json.dumps(secret)[1:-1]}
    raw = secret.encode("utf-8")
    for encode in (base64.b64encode, base64.urlsafe_b64encode):
        whole = encode(raw).decode("ascii")
        forms.add(whole)
        forms.add(whole.rstrip("="))
        for shift in (0, 1, 2):
            shifted = encode(b"\0" * shift + raw).decode("ascii")
            core = shifted[4:] if shift else shifted
            if (shift + len(raw)) % 3:
                core = core[:-4]
            forms.add(core)
    return {form for form in forms if len(form) >= MIN_SECRET_CHARS}


def _usable(secrets: Iterable[str]) -> list[str]:
    return [s for s in secrets if isinstance(s, str) and len(s) >= MIN_SECRET_CHARS]


def scrub(text: str, secrets: Iterable[str]) -> str:
    forms: set[str] = set()
    for secret in _usable(secrets):
        forms |= _secret_forms(secret)
    for form in sorted(forms, key=len, reverse=True):
        text = text.replace(form, CREDENTIAL_REMOVED)
    return text


def scrub_value(value: Any, secrets: Iterable[str]) -> Any:
    known = _usable(secrets)
    if isinstance(value, str):
        return scrub(value, known)
    if isinstance(value, (bytes, bytearray)):
        try:
            return scrub(bytes(value).decode("utf-8"), known)
        except UnicodeDecodeError:
            cleaned = bytes(value)
            for secret in known:
                cleaned = cleaned.replace(secret.encode("utf-8"), CREDENTIAL_REMOVED.encode("ascii"))
            return cleaned
    if isinstance(value, dict):
        return {scrub_value(k, known): scrub_value(v, known) for k, v in value.items()}
    if isinstance(value, list):
        return [scrub_value(v, known) for v in value]
    if isinstance(value, tuple):
        return tuple(scrub_value(v, known) for v in value)
    return value


def _is_transport_logger(name: str) -> bool:
    return any(name == root or name.startswith(root + ".") for root in _TRANSPORT_LOGGERS)


def _is_mcp_logger(name: str) -> bool:
    return name == "mcp" or name.startswith("mcp.")


class _ContainmentFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        scope = _SCOPE.get()
        if scope is None or getattr(record, _PROCESSED_MARK, False):
            return True
        if _is_transport_logger(record.name):
            return False
        if _is_mcp_logger(record.name) and record.levelno <= logging.DEBUG:
            return False
        try:
            message = record.getMessage()
        except (TypeError, ValueError, KeyError):
            message = str(record.msg)
        if record.exc_info and record.exc_info[0] is not None:
            message = f"{message} ({record.exc_info[0].__name__})"
        record.msg = scrub(message, scope.secrets)
        record.args = None
        record.exc_info = None
        record.exc_text = None
        record.stack_info = None
        for key in list(record.__dict__):
            if key not in _STANDARD_RECORD_FIELDS and key not in _KEPT_ID_FIELDS:
                del record.__dict__[key]
        setattr(record, _PROCESSED_MARK, True)
        return True


_FILTER = _ContainmentFilter()


def _attach(target: logging.Filterer) -> None:
    if _FILTER not in target.filters:
        target.addFilter(_FILTER)


def install_log_containment() -> None:
    for handler in logging.getLogger().handlers:
        _attach(handler)
    for name in _CONTAINED_LOGGERS:
        logger = logging.getLogger(name)
        _attach(logger)
        for handler in logger.handlers:
            _attach(handler)


@contextmanager
def credential_scope(secrets: Iterable[str] = ()) -> Iterator[CredentialScope]:
    install_log_containment()
    outer = _SCOPE.get()
    scope = CredentialScope(list(outer.secrets) if outer else [])
    for secret in secrets:
        scope.add(secret)
    reset = _SCOPE.set(scope)
    try:
        yield scope
    finally:
        _SCOPE.reset(reset)


def origin_of(url: httpx.URL | str) -> str:
    parsed = httpx.URL(url) if isinstance(url, str) else url
    scheme = parsed.scheme.lower()
    port = parsed.port or {"https": 443, "http": 80}.get(scheme, 0)
    return f"{scheme}://{parsed.host.lower().rstrip('.')}:{port}"


class _LimitedStream(httpx.AsyncByteStream):
    def __init__(self, inner: httpx.AsyncByteStream, limit: int, refuse: Callable[[Exception], None]) -> None:
        self._inner = inner
        self._limit = limit
        self._refuse = refuse
        self._received = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        async for chunk in self._inner:
            self._received += len(chunk)
            if self._received > self._limit:
                await self.aclose()
                self._refuse(ResponseTooLarge())
            yield chunk

    async def aclose(self) -> None:
        await self._inner.aclose()


class PinnedOriginTransport(httpx.AsyncBaseTransport):
    def __init__(
        self,
        origin: str,
        max_receive_bytes: int,
        inner: httpx.AsyncBaseTransport,
        on_refused: Callable[[], None] | None = None,
    ) -> None:
        self._origin = origin_of(origin)
        self._max = max_receive_bytes
        self._inner = inner
        self._on_refused = on_refused
        self.failure: Exception | None = None

    def _refuse(self, exc: Exception) -> None:
        if self.failure is None:
            self.failure = exc
        if self._on_refused is not None:
            self._on_refused()
        raise exc

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if self.failure is not None:
            raise self.failure
        if request.url.scheme != "https" or origin_of(request.url) != self._origin:
            self._refuse(DestinationRefused("origin"))
        try:
            response = await self._inner.handle_async_request(request)
        except SSRFRejected:
            self._refuse(DestinationRefused("address"))
            raise
        if 300 <= response.status_code < 400:
            await response.aclose()
            self._refuse(DestinationRefused("redirect"))
        encoding = response.headers.get("content-encoding", "").strip().lower()
        if encoding not in ("", "identity"):
            await response.aclose()
            self._refuse(DestinationRefused("encoding"))
        stream = response.stream
        if not isinstance(stream, httpx.AsyncByteStream):
            await response.aclose()
            self._refuse(DestinationRefused("stream"))
        assert isinstance(stream, httpx.AsyncByteStream)
        return httpx.Response(
            status_code=response.status_code,
            headers=response.headers,
            stream=_LimitedStream(stream, self._max, self._refuse),
            extensions=response.extensions,
        )

    async def aclose(self) -> None:
        await self._inner.aclose()


def _default_inner() -> httpx.AsyncBaseTransport:
    return SSRFGuardAsyncTransport(https_only=True, private_networks="refuse")


def _client_headers(headers: dict[str, str] | None) -> dict[str, str]:
    merged = {k: v for k, v in (headers or {}).items() if k.lower() != "accept-encoding"}
    merged["Accept-Encoding"] = "identity"
    return merged


class PinnedClientFactory:
    def __init__(self, conn: PinnedConnection, inner: httpx.AsyncBaseTransport | None) -> None:
        self._conn = conn
        self._inner = inner
        self.on_refused: Callable[[], None] | None = None
        self.transports: list[PinnedOriginTransport] = []

    @property
    def failure(self) -> Exception | None:
        for transport in self.transports:
            if transport.failure is not None:
                return transport.failure
        return None

    def __call__(
        self,
        headers: dict[str, str] | None = None,
        timeout: httpx.Timeout | None = None,
        auth: httpx.Auth | None = None,
    ) -> httpx.AsyncClient:
        transport = PinnedOriginTransport(
            self._conn.endpoint,
            self._conn.max_receive_bytes,
            self._inner or _default_inner(),
            on_refused=self._notify,
        )
        self.transports.append(transport)
        return httpx.AsyncClient(
            headers=_client_headers(headers),
            timeout=httpx.Timeout(self._conn.timeout_s),
            follow_redirects=False,
            transport=transport,
        )

    def _notify(self) -> None:
        if self.on_refused is not None:
            self.on_refused()


def pinned_http_client_factory(
    conn: PinnedConnection, *, inner: httpx.AsyncBaseTransport | None = None
) -> PinnedClientFactory:
    return PinnedClientFactory(conn, inner)


async def pinned_get(
    url: str,
    token: str,
    *,
    timeout_s: float,
    max_bytes: int,
    inner: httpx.AsyncBaseTransport | None = None,
) -> tuple[int, bytes]:
    with credential_scope([token]):
        transport = PinnedOriginTransport(origin_of(url), max_bytes, inner or _default_inner())
        async with (
            httpx.AsyncClient(
                headers=_client_headers({"Authorization": f"Bearer {token}"}),
                timeout=httpx.Timeout(timeout_s),
                follow_redirects=False,
                transport=transport,
            ) as client,
            client.stream("GET", url) as response,
        ):
            body = bytearray()
            async for chunk in response.aiter_raw():
                body.extend(chunk)
            return response.status_code, bytes(body)
