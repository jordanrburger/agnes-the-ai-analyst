"""App-level security-response-headers middleware.

Sets baseline security headers on every response so protection does not depend
on the bundled Caddy reverse proxy: a deployment behind a different TLS
terminator (a supported topology) would otherwise serve the entire
authenticated UI with no clickjacking / MIME-sniffing / transport-downgrade
defenses and no CSP. Behind Caddy these are simply re-affirmed — Caddy sets the
same values at the edge, so there is no conflict.

Implemented as a PURE ASGI middleware (not ``BaseHTTPMiddleware``) so it does
not buffer response bodies — the app serves SSE/streamable-MCP responses, which
``BaseHTTPMiddleware`` would break. Headers are added on ``http.response.start``
with ``setdefault`` so a route that sets its own value (e.g. the hardened
marketplace endpoint's stricter CSP) is never overridden.

The Content-Security-Policy here is deliberately a NON-breaking subset
(``frame-ancestors`` / ``object-src`` / ``base-uri``): it blocks framing,
plugin/object embeds and ``<base>`` hijacking without constraining script /
style / img / connect sources, so it cannot break the existing inline-styled
dashboard pages. A full nonce-based ``script-src`` CSP is tracked as a follow-up.
"""

from __future__ import annotations

import re

from starlette.datastructures import MutableHeaders

from app.middleware.frame_embedding import embedded_page

# Non-breaking CSP subset — see module docstring.
_CSP = "frame-ancestors 'none'; object-src 'none'; base-uri 'self'"

# Always-safe headers — applied to every response including proxied Data Apps.
_STATIC_HEADERS = {
    "x-content-type-options": "nosniff",
    "referrer-policy": "strict-origin-when-cross-origin",
}

# Framing / embedding restrictions. These are the headers that would break a
# reverse-proxied hosted Data App (`/apps/<slug>/...`) — user-authored content
# that may legitimately rely on being embedded in a frame, on `<object>` /
# `<embed>`, or on a remote `<base>`. Skipped for proxied-app responses (the
# app controls its own framing/CSP); still applied to the Agnes `/apps`
# dashboard and every other Agnes-owned surface.
_FRAMING_HEADERS = {
    "x-frame-options": "DENY",
    "content-security-policy": _CSP,
}

_EMBEDDED_CSP = _CSP.replace("frame-ancestors 'none'", "frame-ancestors 'self'")

_HSTS = "max-age=31536000; includeSubDomains"

# Mirrors app.artifacts.headers.FRAME_ALLOWLIST_SENTINEL (a literal here so
# this middleware imports nothing from a feature package).
_FRAME_ALLOWLIST_SENTINEL = "x-agnes-frame-allowlist"

_DATA_APP_PROXY_PATH_RE = re.compile(r"^/apps/[^/]+/")


def _main_origin() -> str:
    from urllib.parse import urlsplit

    from app.instance_config import get_public_url

    try:
        parts = urlsplit(get_public_url())
        netloc = parts.netloc
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or not netloc or "@" in netloc:
        return ""
    return f"{parts.scheme}://{netloc}"


def _app_subdomain_framing_origin(scope) -> str:
    host = dict(scope.get("headers") or {}).get(b"host", b"").decode("latin-1").strip()
    if not host:
        return ""
    from app.auth._common import _is_own_data_app_origin

    if not _is_own_data_app_origin(f"https://{host}/"):
        return ""
    return _main_origin()


class SecurityHeadersMiddleware:
    """Inject baseline security headers on every HTTP response."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # scope["scheme"] reflects X-Forwarded-Proto when uvicorn runs with
        # --proxy-headers, so HSTS is emitted whenever the edge served HTTPS.
        is_https = scope.get("scheme") == "https"

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for key, value in _STATIC_HEADERS.items():
                    headers.setdefault(key, value)
                if is_https:
                    headers.setdefault("strict-transport-security", _HSTS)
                # A response whose own CSP names an explicit frame-ancestors
                # allowlist (the artifact embed the main origin frames) says
                # so with a private sentinel: X-Frame-Options cannot express
                # "this one other origin", so none is defaulted onto it. The
                # sentinel never leaves the process.
                frame_allowlisted = _FRAME_ALLOWLIST_SENTINEL in headers
                if frame_allowlisted:
                    del headers[_FRAME_ALLOWLIST_SENTINEL]
                framing_origin = _app_subdomain_framing_origin(scope)
                if framing_origin:
                    if "content-security-policy" not in headers and "x-frame-options" not in headers:
                        headers["content-security-policy"] = _CSP.replace(
                            "frame-ancestors 'none'", f"frame-ancestors {framing_origin}"
                        )
                elif not _DATA_APP_PROXY_PATH_RE.match(scope.get("path", "")):
                    if embedded_page(scope) is not None and "content-security-policy" not in headers:
                        headers["content-security-policy"] = _EMBEDDED_CSP
                        frame_allowlisted = True
                    for key, value in _FRAMING_HEADERS.items():
                        if frame_allowlisted and key == "x-frame-options":
                            continue
                        headers.setdefault(key, value)
            await send(message)

        await self.app(scope, receive, send_wrapper)
