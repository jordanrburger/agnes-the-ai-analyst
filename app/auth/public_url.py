"""Public Agnes origin for OAuth discovery, redirects, and connector metadata."""

from __future__ import annotations

import functools
import ipaddress
import logging
import os
import re
import socket
from urllib.parse import urlsplit

from starlette.requests import Request

logger = logging.getLogger(__name__)


def pinned_public_base_url() -> str | None:
    """Return an operator-pinned public origin, if configured."""
    for key in ("AGNES_BASE_URL", "SERVER_URL"):
        val = os.environ.get(key)
        if val:
            return val.rstrip("/")
    return None


def public_base_url(*, request: Request | None = None) -> str:
    """Public HTTPS/HTTP origin for this Agnes instance (no trailing slash).

    Resolution order:
    1. ``AGNES_BASE_URL`` (connector / Cowork bundles)
    2. ``SERVER_URL`` (general external links)
    3. Incoming request ``base_url`` (proxy-aware when env is unset)
    4. ``http://localhost:8000`` (local dev fallback)
    """
    pinned = pinned_public_base_url()
    if pinned:
        return pinned
    if request is not None:
        return str(request.base_url).rstrip("/")
    return "http://localhost:8000"


_LEGACY_IPV4_PART = re.compile(r"^(?:0[xX][0-9a-fA-F]*|[0-9]+)$")
_NON_ROUTABLE_SUFFIXES = (".localhost", ".local", ".internal")


def _address_is_routable(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return not (address.is_loopback or address.is_unspecified or address.is_link_local or address.is_multicast)


def _is_routable_host(hostname: str | None) -> bool:
    host = (hostname or "").strip().lower()
    if not host or host.endswith(".") or host == "localhost" or host.endswith(_NON_ROUTABLE_SUFFIXES):
        return False
    try:
        return _address_is_routable(ipaddress.ip_address(host))
    except ValueError:
        pass
    parts = host.split(".")
    if len(parts) <= 4 and all(_LEGACY_IPV4_PART.match(part) for part in parts):
        try:
            packed = socket.inet_aton(host)
        except OSError:
            return False
        return _address_is_routable(ipaddress.ip_address(packed))
    return "." in host


def shareable_origin(request: Request | None = None) -> str | None:
    from app.instance_config import absolute_http_origin, get_public_url

    configured = absolute_http_origin(get_public_url())
    if configured:
        return configured
    if request is None:
        return None
    candidate = absolute_http_origin(str(request.base_url))
    if candidate and _is_routable_host(urlsplit(candidate).hostname):
        return candidate
    return None


def mcp_issuer_url(*, request: Request | None = None) -> str:
    """OAuth issuer / MCP resource URL for the streamable connector."""
    return f"{public_base_url(request=request)}/api/mcp/http"


class _InvalidDomainAlias(ValueError):
    """Internal signal: a raw ``DOMAIN_ALIAS`` value isn't a single bare host."""


# One DNS name / IPv4 literal (labels of letters, digits and hyphens joined by
# dots) or one bracketed IPv6 literal, optionally followed by ``:port``.
_ALIAS_VALUE_RE = re.compile(
    r"^(?:[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)*"
    r"|\[[0-9A-Fa-f:.]+\])"
    r"(?::[0-9]{1,5})?$"
)


def _parse_domain_alias_value(raw: str) -> tuple[str, int | None]:
    """Parse one non-empty ``DOMAIN_ALIAS`` value into ``(host, port)``.

    Accepts exactly one host — a DNS name or IPv4 literal (``old.example.com``,
    lower-cased) or a bracketed IPv6 literal — with an optional ``:port``: the
    same value Caddy uses verbatim as the alias site address, so the two
    layers can never disagree about it. Everything else raises
    ``_InvalidDomainAlias``: a URL with a scheme (Caddy would bind ``http://…``
    as a plain-HTTP site while the app advertised the pinned scheme), a
    wildcard (``*.example.com`` — Caddy routes it, the literal never matches a
    dialled host), userinfo (``user@host``), a comma-joined list, whitespace,
    or a value carrying a path, query or fragment. Caddy's site address can
    only ever name one host, so a value that doesn't reduce to exactly one is
    a misconfiguration, not a list to pick from.
    """
    if not _ALIAS_VALUE_RE.fullmatch(raw):
        raise _InvalidDomainAlias(raw)
    try:
        parsed = urlsplit(f"//{raw}")
        if not parsed.hostname:
            raise _InvalidDomainAlias(raw)
        port = parsed.port
    except ValueError as exc:  # malformed IPv6 literal, non-numeric or out-of-range port
        raise _InvalidDomainAlias(raw) from exc
    return parsed.hostname, port


@functools.cache
def _cached_alias_host_and_port(raw: str) -> tuple[str, int | None] | None:
    """Parse ``raw`` and cache the result, so a malformed value logs its
    warning exactly once — not on every call, since ``alias_hosts()`` and
    ``alias_public_base_url()`` re-read the env on every request."""
    if not raw:
        return None
    try:
        return _parse_domain_alias_value(raw)
    except _InvalidDomainAlias:
        logger.warning("DOMAIN_ALIAS=%r is not a single hostname — ignoring", raw)
        return None


def alias_hosts() -> frozenset[str]:
    """Configured ``DOMAIN_ALIAS`` host(s), lower-cased.

    Reads the env var on every call, same style as ``pinned_public_base_url()``.
    Caddy's alias site block can only ever name one host, so this is at most a
    single-element set today.
    """
    parsed = _cached_alias_host_and_port(os.environ.get("DOMAIN_ALIAS", ""))
    return frozenset({parsed[0]}) if parsed else frozenset()


def alias_public_base_url(*, request: Request) -> str | None:
    """Origin for the configured alias host, if ``request`` was dialled at it.

    ``None`` unless ALL hold: a pinned public origin is configured
    (``pinned_public_base_url()``), the incoming request's hostname equals
    the configured alias host, and the alias host differs from the pinned
    origin's own hostname — an alias equal to the canonical host is a no-op
    configuration, not a second identity. The returned origin is the PINNED
    scheme plus the alias host, carrying the alias's configured port when one
    was given.

    Reads ``request.url.hostname``, never ``netloc``: the latter carries
    whatever port the client dialled, which would make ``Host:
    old.example.com:9999`` a non-match. A ``Host`` header that fails
    Starlette's ``_HOST_RE`` falls back to ``scope["server"]`` before this
    function ever sees it, so a forged header cannot spoof a match either.
    """
    pinned = pinned_public_base_url()
    if pinned is None:
        return None
    parsed = _cached_alias_host_and_port(os.environ.get("DOMAIN_ALIAS", ""))
    if parsed is None:
        return None
    alias_host, alias_port = parsed
    if (request.url.hostname or "").lower() != alias_host:
        return None
    pinned_parts = urlsplit(pinned)
    if alias_host == (pinned_parts.hostname or "").lower():
        return None
    # urlsplit().hostname strips the brackets from an IPv6 literal; a URL needs them back.
    host_for_url = f"[{alias_host}]" if ":" in alias_host else alias_host
    netloc = f"{host_for_url}:{alias_port}" if alias_port is not None else host_for_url
    return f"{pinned_parts.scheme}://{netloc}"


def mcp_resource_url(*, request: Request) -> str:
    """OAuth ``resource`` URL for the streamable connector for ``request``.

    The alias origin's ``/api/mcp/http`` when the request was dialled at the
    configured ``DOMAIN_ALIAS`` host, else the canonical ``mcp_issuer_url()``
    — the same URL used as the OAuth issuer.
    """
    alias = alias_public_base_url(request=request)
    if alias is not None:
        return f"{alias}/api/mcp/http"
    return mcp_issuer_url(request=request)


_MCP_RESOURCE_PATH = "/api/mcp/http"
_DEFAULT_PORTS = {"http": 80, "https": 443}


def _origin_key(url: str) -> tuple[str, str, int | None]:
    """``(scheme, host, effective port)`` of ``url`` for origin comparison.

    Raises ``ValueError`` (via ``urlsplit``/``.port``) for a malformed URL.
    """
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    # `is not None`, not `or`: an explicit `:0` is a distinct origin, not the default port.
    port = parts.port if parts.port is not None else _DEFAULT_PORTS.get(scheme)
    return scheme, (parts.hostname or "").lower(), port


def canonical_mcp_resource(value: str | None) -> str | None:
    """Map an RFC 8707 resource indicator onto this instance's one MCP resource.

    Agnes is both the authorization server and the only resource server for
    the tokens it issues, so every indicator that names this server — the
    canonical origin or the configured ``DOMAIN_ALIAS`` origin, at the
    connector path, a sub-path of it, or the bare origin (a trailing slash is
    tolerated) — maps onto the canonical ``mcp_issuer_url()``. ``None`` (no
    indicator sent) maps there too. Anything else returns ``None``: it is not
    a resource this server serves. Without a pinned public origin there is
    nothing to compare the origin against, so only the path is checked.
    """
    canonical = mcp_issuer_url()
    if value is None:
        return canonical
    try:
        parts = urlsplit(value)
        if parts.scheme.lower() not in _DEFAULT_PORTS or not parts.hostname or parts.query or parts.fragment:
            return None
        path = parts.path.rstrip("/")
        if path not in ("", _MCP_RESOURCE_PATH) and not path.startswith(f"{_MCP_RESOURCE_PATH}/"):
            return None
        pinned = pinned_public_base_url()
        if pinned is not None:
            allowed = {_origin_key(pinned)}
            alias = _cached_alias_host_and_port(os.environ.get("DOMAIN_ALIAS", ""))
            if alias is not None:
                pinned_scheme = urlsplit(pinned).scheme.lower()
                alias_port = alias[1] if alias[1] is not None else _DEFAULT_PORTS.get(pinned_scheme)
                allowed.add((pinned_scheme, alias[0], alias_port))
            if _origin_key(value) not in allowed:
                return None
    except ValueError:
        return None
    return canonical


def cookie_secure(request: Request | None = None) -> bool:
    """Whether to set the ``Secure`` flag on the auth session cookie.

    True whenever the deployment is served over HTTPS. Historically keyed ONLY
    on the ``DOMAIN`` env var (the bundled-Caddy profile variable), so a
    deployment behind a different TLS terminator that didn't set ``DOMAIN``
    emitted the 30-day session-token cookie WITHOUT ``Secure`` — exposing it in
    cleartext on any accidental plain-HTTP request. Now derives from the
    resolved public origin (``AGNES_BASE_URL`` / ``SERVER_URL``) and, when a
    request is passed, its scheme (proxy-aware via uvicorn ``--proxy-headers`` +
    ``X-Forwarded-Proto``); ``DOMAIN`` is kept as a positive signal so the
    bundled-Caddy default is unaffected.
    """
    if os.environ.get("DOMAIN", ""):
        return True
    return public_base_url(request=request).startswith("https://")
