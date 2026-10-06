from __future__ import annotations

import base64
import ipaddress
import json
import logging
import socket
from collections.abc import AsyncIterator, Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, NoReturn
from urllib.parse import quote, quote_plus, urlparse

import anyio
import httpx2

from src.net.ssrf_safe_client import SSRFGuardHttpx2AsyncTransport, SSRFRejected

CREDENTIAL_REMOVED = "[credential removed]"
MIN_SECRET_CHARS = 8

_TRANSPORT_LOGGERS = ("httpx", "httpcore", "httpx2", "httpcore2", "h11", "h2", "hpack")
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


class UpstreamFailure(Exception):
    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


class UpstreamRpcError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__("upstream_rpc_error")
        self.code = code
        self.detail = message

    def __repr__(self) -> str:
        return f"UpstreamRpcError(code={self.code})"


@dataclass(frozen=True)
class PinnedConnection:
    endpoint: str
    token: str = field(repr=False)
    timeout_s: float
    max_receive_bytes: int


@dataclass
class CredentialScope:
    own: list[str] = field(default_factory=list, repr=False)
    parent: CredentialScope | None = field(default=None, repr=False)

    @property
    def secrets(self) -> list[str]:
        inherited = self.parent.secrets if self.parent is not None else []
        return [*inherited, *(s for s in self.own if s not in inherited)]

    def add(self, secret: str | None) -> None:
        if secret and secret not in self.own:
            self.own.append(secret)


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


def _safe_str(value: object) -> str:
    try:
        return str(value)
    except Exception:  # noqa: BLE001
        return f"<unprintable {type(value).__name__}>"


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
        except Exception:  # noqa: BLE001
            message = _safe_str(record.msg)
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
    if logging.lastResort is not None:
        _attach(logging.lastResort)
    for name in _CONTAINED_LOGGERS:
        logger = logging.getLogger(name)
        _attach(logger)
        for handler in logger.handlers:
            _attach(handler)


@contextmanager
def credential_scope(secrets: Iterable[str] = ()) -> Iterator[CredentialScope]:
    install_log_containment()
    scope = CredentialScope(parent=_SCOPE.get())
    for secret in secrets:
        scope.add(secret)
    reset = _SCOPE.set(scope)
    try:
        yield scope
    finally:
        _SCOPE.reset(reset)


def origin_of(url: httpx2.URL | str) -> str:
    parsed = httpx2.URL(url) if isinstance(url, str) else url
    scheme = parsed.scheme.lower()
    port = parsed.port or {"https": 443, "http": 80}.get(scheme, 0)
    return f"{scheme}://{parsed.host.lower().rstrip('.')}:{port}"


class _LimitedStream(httpx2.AsyncByteStream):
    def __init__(self, inner: httpx2.AsyncByteStream, limit: int, refuse: Callable[[Exception], None]) -> None:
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


class PinnedOriginTransport(httpx2.AsyncBaseTransport):
    def __init__(
        self,
        origin: str,
        max_receive_bytes: int,
        inner: httpx2.AsyncBaseTransport,
        on_refused: Callable[[], None] | None = None,
    ) -> None:
        self._origin = origin_of(origin)
        self._max = max_receive_bytes
        self._inner = inner
        self._on_refused = on_refused
        self.failure: Exception | None = None

    def _refuse(self, exc: Exception) -> NoReturn:
        if self.failure is None:
            self.failure = exc
        if self._on_refused is not None:
            self._on_refused()
        raise exc

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if self.failure is not None:
            raise self.failure
        if request.url.scheme != "https" or origin_of(request.url) != self._origin:
            self._refuse(DestinationRefused("origin"))
        try:
            response = await self._inner.handle_async_request(request)
        except SSRFRejected:
            self._refuse(DestinationRefused("address"))
        if 300 <= response.status_code < 400:
            await response.aclose()
            self._refuse(DestinationRefused("redirect"))
        encoding = response.headers.get("content-encoding", "").strip().lower()
        if encoding not in ("", "identity"):
            await response.aclose()
            self._refuse(DestinationRefused("encoding"))
        stream = response.stream
        if not isinstance(stream, httpx2.AsyncByteStream):
            await response.aclose()
            self._refuse(DestinationRefused("stream"))
        return httpx2.Response(
            status_code=response.status_code,
            headers=response.headers,
            stream=_LimitedStream(stream, self._max, self._refuse),
            extensions=response.extensions,
        )

    async def aclose(self) -> None:
        await self._inner.aclose()


_SHARED_ADDRESS_SPACE = ipaddress.ip_network("100.64.0.0/10")
_NAT64_PREFIXES = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))


def _embedded_ipv4(addr: ipaddress.IPv6Address) -> list[ipaddress.IPv4Address]:
    embedded: list[ipaddress.IPv4Address] = []
    if addr.ipv4_mapped is not None:
        embedded.append(addr.ipv4_mapped)
    if addr.sixtofour is not None:
        embedded.append(addr.sixtofour)
    if addr.teredo is not None:
        embedded.extend(addr.teredo)
    if any(addr in net for net in _NAT64_PREFIXES):
        embedded.append(ipaddress.IPv4Address(int(addr) & 0xFFFFFFFF))
    if int(addr) >> 32 == 0:
        embedded.append(ipaddress.IPv4Address(int(addr) & 0xFFFFFFFF))
    return embedded


def _ipv4_is_public(addr: ipaddress.IPv4Address) -> bool:
    return addr.is_global and not addr.is_multicast and addr not in _SHARED_ADDRESS_SPACE


def is_public_address(raw: str) -> bool:
    try:
        addr = ipaddress.ip_address(raw.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv4Address):
        return _ipv4_is_public(addr)
    if not addr.is_global or addr.is_multicast or addr.is_site_local:
        return False
    return all(_ipv4_is_public(v4) for v4 in _embedded_ipv4(addr))


def resolve_public(url: str) -> tuple[bool, str, str]:
    try:
        parts = urlparse(url)
    except ValueError:
        return False, "bad_url", ""
    if parts.scheme != "https":
        return False, "unsupported_scheme", ""
    host = parts.hostname or ""
    if not host:
        return False, "missing_host", ""
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False, "dns_failure", ""
    chosen = ""
    for info in infos:
        ip = str(info[4][0])
        if not is_public_address(ip):
            return False, "address_not_public", ""
        if not chosen and info[0] == socket.AF_INET:
            chosen = ip
    if not chosen and infos:
        chosen = str(infos[0][4][0])
    if not chosen:
        return False, "no_address", ""
    return True, "", chosen


class PublicOnlyTransport(SSRFGuardHttpx2AsyncTransport):
    def __init__(self) -> None:
        super().__init__(https_only=True, private_networks="refuse")

    def _resolve(self, url: str) -> tuple[bool, str, str]:
        return resolve_public(url)


def _default_inner() -> httpx2.AsyncBaseTransport:
    return PublicOnlyTransport()


def access_deadline(key: str) -> float:
    from src.wallet.access_adapters import access_setting

    return float(access_setting(key))


def _client_headers(headers: dict[str, str] | None) -> dict[str, str]:
    merged = {k: v for k, v in (headers or {}).items() if k.lower() != "accept-encoding"}
    merged["Accept-Encoding"] = "identity"
    return merged


class PinnedClientFactory:
    def __init__(self, conn: PinnedConnection, inner: httpx2.AsyncBaseTransport | None) -> None:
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
        timeout: httpx2.Timeout | None = None,
        auth: httpx2.Auth | None = None,
    ) -> httpx2.AsyncClient:
        transport = PinnedOriginTransport(
            self._conn.endpoint,
            self._conn.max_receive_bytes,
            self._inner or _default_inner(),
            on_refused=self._notify,
        )
        self.transports.append(transport)
        return httpx2.AsyncClient(
            headers=_client_headers(headers),
            timeout=httpx2.Timeout(self._conn.timeout_s),
            follow_redirects=False,
            transport=transport,
        )

    def _notify(self) -> None:
        if self.on_refused is not None:
            self.on_refused()


def pinned_http_client_factory(
    conn: PinnedConnection, *, inner: httpx2.AsyncBaseTransport | None = None
) -> PinnedClientFactory:
    return PinnedClientFactory(conn, inner)


async def pinned_get(
    url: str,
    token: str,
    *,
    timeout_s: float,
    max_bytes: int,
    inner: httpx2.AsyncBaseTransport | None = None,
    deadline_s: float | None = None,
) -> tuple[int, bytes]:
    deadline = deadline_s if deadline_s is not None else access_deadline("access_provision_timeout_seconds")
    with credential_scope([token]), anyio.fail_after(deadline):
        transport = PinnedOriginTransport(origin_of(url), max_bytes, inner or _default_inner())
        async with (
            httpx2.AsyncClient(
                headers=_client_headers({"Authorization": f"Bearer {token}"}),
                timeout=httpx2.Timeout(timeout_s),
                follow_redirects=False,
                transport=transport,
            ) as client,
            client.stream("GET", url) as response,
        ):
            body = bytearray()
            async for chunk in response.aiter_raw():
                body.extend(chunk)
            return response.status_code, bytes(body)
