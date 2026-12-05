"""Shared SSRF-safe outbound HTTP client machinery.

Extracted from ``src.marketplace_asset_mirror`` (the curated-marketplace
asset mirror was the first caller to need it) so every OTHER outbound fetch
of an admin/curator/upstream-controlled URL gets the exact same
DNS-rebinding-safe, redirect-revalidating guard without re-implementing it
per caller. The first new consumer is ``connectors.mcp.oauth_client``
(RFC 9728 / RFC 8414 / RFC 7591 discovery, dynamic client registration, and
token exchange/refresh traffic against an upstream MCP source's
authorization server — 2026-07-30 outbound MCP OAuth sources spec).

Two threats against the naive "validate URL, then GET" pattern:

1. **Redirect bypass** — without revalidation, an attacker 302s to
   ``http://169.254.169.254/...`` and the caller fetches cloud metadata.
2. **DNS rebinding** — without IP pinning, the connect-time DNS lookup can
   return a different IP than the validation lookup.

httpx makes both defences collapse into a single custom ``Transport``:
httpx invokes ``handle_request()`` (sync) / ``handle_async_request()``
(async) on EVERY outgoing request — including every redirect hop — so
re-running SSRF validation in the transport closes the redirect bypass for
free. Within that hook we also rewrite the URL host to the IP we just
validated and stash the original hostname in the ``Host`` header + the
``sni_hostname`` extension so TLS SNI / certificate verification still bind
to the caller-supplied hostname.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from typing import Literal, Optional, Tuple
from urllib.parse import urlparse

import httpx
import httpx2

#: Sane default timeout/redirect caps for callers that don't override them.
DEFAULT_TIMEOUT_SEC = 30
DEFAULT_MAX_REDIRECTS = 5

PrivateNetworks = Literal["refuse", "allow", "require"]
PRIVATE_NETWORKS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("fc00::/7"),
)
SITE_LOCAL_NETWORKS = (ipaddress.ip_network("fec0::/10"),)
INSTANCE_SERVICE_NETWORKS = (ipaddress.ip_network("fd00:ec2::/32"),)
_PRIVATE_NETWORK_MODES = frozenset({"refuse", "allow", "require"})


def resolve_safe(
    url: str,
    *,
    https_only: bool = False,
    private_networks: PrivateNetworks = "refuse",
    require_global: bool = False,
) -> Tuple[bool, str, str]:
    """Reject URLs we shouldn't follow and return the IP the caller MUST connect to.

    Returns ``(ok, reason, pinned_ip)``. On rejection ``pinned_ip`` is empty.

    Why the pinned IP matters: ``urllib`` would otherwise re-resolve the
    hostname at connection time, and an attacker-controlled DNS server can
    return a public IP for the validation lookup and ``127.0.0.1`` /
    ``169.254.169.254`` for the connection lookup (DNS rebinding). Resolving
    once here and connecting to that exact IP defeats the rebind. ALL
    addresses returned by ``getaddrinfo`` are validated — round-robin DNS
    that mixes public + private IPs is treated as unsafe regardless of which
    one we'd have picked first.

    ``https_only`` rejects a plain ``http://`` scheme outright — used by
    callers (e.g. the outbound MCP OAuth client) whose traffic must never
    downgrade to cleartext, even for a same-origin redirect hop.
    """
    if private_networks not in _PRIVATE_NETWORK_MODES:
        raise ValueError(f"unknown private_networks mode: {private_networks!r}")
    try:
        parts = urlparse(url)
    except ValueError as e:
        return False, f"bad_url: {e}", ""
    allowed_schemes = ("https",) if https_only else ("http", "https")
    if parts.scheme not in allowed_schemes:
        return False, f"unsupported_scheme: {parts.scheme}", ""
    host = parts.hostname or ""
    if not host:
        return False, "missing_host", ""
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as e:
        return False, f"dns_failure: {e}", ""

    chosen_ip = ""
    for info in infos:
        sockaddr = info[4]
        ip_str = sockaddr[0]
        try:
            addr = ipaddress.ip_address(ip_str)
        except ValueError:
            return False, f"unparseable_address: {ip_str}", ""
        if any(addr in net for net in INSTANCE_SERVICE_NETWORKS):
            return False, f"address_in_blocked_range: {ip_str}", ""
        in_private_network = private_networks != "refuse" and any(addr in net for net in PRIVATE_NETWORKS)
        if private_networks == "require" and not in_private_network:
            return False, f"address_not_private: {ip_str}", ""
        if not in_private_network and (
            addr.is_private
            or addr.is_loopback
            or addr.is_link_local
            or addr.is_multicast
            or addr.is_reserved
            or addr.is_unspecified
        ):
            return False, f"address_in_blocked_range: {ip_str}", ""
        if require_global and (not addr.is_global or any(addr in net for net in SITE_LOCAL_NETWORKS)):
            return False, f"address_not_global: {ip_str}", ""
        # AWS / GCP / Azure metadata endpoints fall under is_link_local
        # (169.254.169.254) above — explicit additional check for IPv6
        # ULA + the broad metadata-style catchall would be belt-and-
        # suspenders only.
        # Prefer the first IPv4 result for connection pinning (broader CDN
        # compatibility); fall back to the first record otherwise.
        if not chosen_ip and info[0] == socket.AF_INET:
            chosen_ip = ip_str
    if not chosen_ip and infos:
        chosen_ip = infos[0][4][0]
    if not chosen_ip:
        return False, "no_address", ""
    return True, "", chosen_ip


def is_private_network_address(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True for an RFC 1918 or ``fc00::/7`` address that is not an
    instance-service (metadata) range: what ``allow`` admits."""
    if any(addr in net for net in INSTANCE_SERVICE_NETWORKS):
        return False
    return any(addr in net for net in PRIVATE_NETWORKS)


def private_networks_for(
    url: str,
    private_networks: PrivateNetworks,
    allowed_private_hosts: frozenset[str] = frozenset(),
) -> PrivateNetworks:
    """The private-network mode for one request: ``allow`` for a host the
    operator listed in ``allowed_private_hosts``, otherwise ``private_networks``.

    Decided per URL, so a redirect from a listed host to an unlisted private
    one is still refused. ``allow`` admits only RFC 1918 and ``fc00::/7``;
    loopback, link-local and metadata addresses stay refused.
    """
    if private_networks != "refuse" or not allowed_private_hosts:
        return private_networks
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return private_networks
    return "allow" if host in allowed_private_hosts else private_networks


class SSRFRejected(Exception):
    """Raised inside the SSRF-guard transports when a (initial or redirected)
    URL fails :func:`resolve_safe`.

    Distinct from ``httpx.RequestError`` so callers can map this to a
    terminal outcome (never retry) rather than a transient network error.
    """

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def _pin_to_validated_ip(request: httpx.Request | httpx2.Request, ip: str) -> httpx.Request | httpx2.Request:
    """The request to put on the wire: the same request addressed to ``ip``,
    with the original authority as ``Host`` and as the TLS SNI name.

    The caller's request keeps its hostname URL, because httpx resolves a
    relative redirect against it; rewriting it in place would make the next
    hop name the pinned IP and lose the host's SSRF allowance.
    """
    headers = request.headers.copy()
    headers["Host"] = request.url.netloc.decode("ascii")
    return type(request)(
        request.method,
        request.url.copy_with(host=ip),
        headers=headers,
        stream=request.stream,
        extensions={**request.extensions, "sni_hostname": request.url.host},
    )


class SSRFGuardTransport(httpx.HTTPTransport):
    """Sync transport that re-validates SSRF rules on every outgoing request
    and pins the connection to the IP it just resolved.

    Redirect re-validation comes for free because httpx invokes
    ``handle_request()`` once per redirect hop (when the client is
    configured with ``follow_redirects=True``). DNS-rebinding defence comes
    from rewriting the URL host to the validated IP — httpcore no longer
    re-resolves the hostname at connect time.

    ``_resolve`` is a small overridable seam (rather than calling
    :func:`resolve_safe` directly from ``handle_request``) so a subclass
    defined in a caller module can route through that module's own
    re-exported, monkeypatchable name — see
    ``src.marketplace_asset_mirror._SSRFGuardTransport`` for the pattern
    that preserves its pre-extraction test seams.
    """

    def __init__(
        self,
        *args,
        https_only: bool = False,
        private_networks: PrivateNetworks = "refuse",
        require_global: bool = False,
        allowed_private_hosts: frozenset[str] = frozenset(),
        **kwargs,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._https_only = https_only
        self._private_networks = private_networks
        self._require_global = require_global
        self._allowed_private_hosts = allowed_private_hosts

    def _resolve(self, url: str) -> Tuple[bool, str, str]:
        return resolve_safe(
            url,
            https_only=self._https_only,
            private_networks=private_networks_for(url, self._private_networks, self._allowed_private_hosts),
            **({"require_global": True} if self._require_global else {}),
        )

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        ok, reason, ip = self._resolve(str(request.url))
        if not ok:
            raise SSRFRejected(reason)
        return super().handle_request(_pin_to_validated_ip(request, ip))


class SSRFGuardAsyncTransport(httpx.AsyncHTTPTransport):
    """Async mirror of :class:`SSRFGuardTransport` — same guarantees, for
    callers (e.g. the outbound MCP OAuth client) that run on ``httpx.AsyncClient``.
    """

    def __init__(
        self,
        *args,
        https_only: bool = False,
        private_networks: PrivateNetworks = "refuse",
        require_global: bool = False,
        allowed_private_hosts: frozenset[str] = frozenset(),
        **kwargs,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._https_only = https_only
        self._private_networks = private_networks
        self._require_global = require_global
        self._allowed_private_hosts = allowed_private_hosts

    def _resolve(self, url: str) -> Tuple[bool, str, str]:
        return resolve_safe(
            url,
            https_only=self._https_only,
            private_networks=private_networks_for(url, self._private_networks, self._allowed_private_hosts),
            **({"require_global": True} if self._require_global else {}),
        )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        # resolve_safe() does a BLOCKING socket.getaddrinfo(); off-load it to
        # a worker thread. Inline, it stalls the whole process's event loop
        # for the length of every lookup — once per request and again per
        # redirect hop — so one unresponsive upstream DNS would freeze
        # unrelated concurrent requests server-wide. The sync transport below
        # is already on its own thread and needs no such care (architecture
        # review on #1124).
        ok, reason, ip = await asyncio.to_thread(self._resolve, str(request.url))
        if not ok:
            raise SSRFRejected(reason)
        return await super().handle_async_request(_pin_to_validated_ip(request, ip))


class SSRFGuardHttpx2AsyncTransport(httpx2.AsyncHTTPTransport):
    def __init__(
        self,
        *args,
        https_only: bool = False,
        private_networks: PrivateNetworks = "refuse",
        require_global: bool = False,
        allowed_private_hosts: frozenset[str] = frozenset(),
        **kwargs,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._https_only = https_only
        self._private_networks = private_networks
        self._require_global = require_global
        self._allowed_private_hosts = allowed_private_hosts

    def _resolve(self, url: str) -> tuple[bool, str, str]:
        return resolve_safe(
            url,
            https_only=self._https_only,
            private_networks=private_networks_for(url, self._private_networks, self._allowed_private_hosts),
            **({"require_global": True} if self._require_global else {}),
        )

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        ok, reason, ip = await asyncio.to_thread(self._resolve, str(request.url))
        if not ok:
            raise SSRFRejected(reason)
        return await super().handle_async_request(_pin_to_validated_ip(request, ip))


def build_client(
    *,
    timeout: float = DEFAULT_TIMEOUT_SEC,
    max_redirects: int = DEFAULT_MAX_REDIRECTS,
    follow_redirects: bool = True,
    https_only: bool = False,
    private_networks: PrivateNetworks = "refuse",
    headers: Optional[dict] = None,
) -> httpx.Client:
    """Build a sync ``httpx.Client`` wired to :class:`SSRFGuardTransport`.

    ``https_only=True`` rejects a plain ``http://`` scheme on the initial
    request AND on every redirect hop — appropriate for traffic that must
    never downgrade to cleartext (e.g. OAuth discovery/token endpoints).
    """
    return httpx.Client(
        transport=SSRFGuardTransport(https_only=https_only, private_networks=private_networks),
        timeout=timeout,
        follow_redirects=follow_redirects,
        max_redirects=max_redirects,
        headers=headers or {},
    )


def build_async_client(
    *,
    timeout: float | httpx.Timeout = DEFAULT_TIMEOUT_SEC,
    max_redirects: int = DEFAULT_MAX_REDIRECTS,
    follow_redirects: bool = True,
    https_only: bool = False,
    private_networks: PrivateNetworks = "refuse",
    headers: Optional[dict] = None,
    allowed_private_hosts: frozenset[str] = frozenset(),
) -> httpx.AsyncClient:
    """Async counterpart of :func:`build_client`.

    ``allowed_private_hosts`` lets each listed host reach a private address,
    checked per request (see :func:`private_networks_for`).
    """
    return httpx.AsyncClient(
        transport=SSRFGuardAsyncTransport(
            https_only=https_only,
            private_networks=private_networks,
            allowed_private_hosts=allowed_private_hosts,
        ),
        timeout=timeout,
        follow_redirects=follow_redirects,
        max_redirects=max_redirects,
        headers=headers or {},
    )
