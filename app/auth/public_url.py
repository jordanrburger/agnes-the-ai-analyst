"""Public Agnes origin for OAuth discovery, redirects, and connector metadata."""

from __future__ import annotations

import functools
import logging
import os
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


def mcp_issuer_url(*, request: Request | None = None) -> str:
    """OAuth issuer / MCP resource URL for the streamable connector."""
    return f"{public_base_url(request=request)}/api/mcp/http"


class _InvalidDomainAlias(ValueError):
    """Internal signal: a raw ``DOMAIN_ALIAS`` value isn't a single bare host."""


def _parse_domain_alias_value(raw: str) -> tuple[str, int | None]:
    """Parse one non-empty ``DOMAIN_ALIAS`` value into ``(host, port)``.

    Accepts a bare host (``old.example.com``, lower-cased), a ``host:port``
    pair, or a scheme-only URL (``https://old.example.com`` — the scheme is
    discarded; ``alias_public_base_url`` always uses the PINNED origin's
    scheme, never the alias value's own). Raises ``_InvalidDomainAlias`` for
    anything else — a comma-joined list, whitespace, or a value carrying a
    path, query or fragment — since Caddy's site address can only ever name
    one host, so a value that doesn't reduce to exactly one is a
    misconfiguration, not a list to pick from.
    """
    if "," in raw or any(ch.isspace() for ch in raw):
        raise _InvalidDomainAlias(raw)
    candidate = raw if "://" in raw else f"//{raw}"
    try:
        parsed = urlsplit(candidate)
        if not parsed.hostname or parsed.path not in ("", "/") or parsed.query or parsed.fragment:
            raise _InvalidDomainAlias(raw)
        port = parsed.port
    except ValueError as exc:  # unbalanced IPv6 brackets, non-numeric or out-of-range port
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
