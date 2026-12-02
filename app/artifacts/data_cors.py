"""CORS for the reader host's live-data routes, and nothing else.

A published document is sandboxed without ``allow-same-origin``
(``app/artifacts/headers.py``), so it runs in an opaque origin and every
``fetch`` its live-data helper makes to ``/p/{share}/data*`` is cross-origin
with ``Origin: null``. The ``Authorization: Bearer <data token>`` header makes
each one pre-flighted. The app-wide ``CORSMiddleware`` rejects that preflight
(``null`` is on no allowlist, and must not be), and does not stamp an
``Access-Control-Allow-Origin`` the browser would accept on the response.

Why answering ``null`` here is safe, and only here:

* the data routes read NO cookie: the bearer data token, minted per document
  response and bound to one artifact, is their whole authority
  (``app/artifacts/reader_auth.py::verify_data_token``). A cross-site page
  holds no token, so CSRF through ``Origin`` is not the threat model;
* ``Access-Control-Allow-Credentials`` is never sent, so a browser never
  attaches the reader host's cookies to these requests anyway (the helper
  sends ``credentials: "omit"`` too);
* the grant is scoped to the reader host (``agnes_artifacts_host``, set
  only by :class:`app.artifacts.host_middleware.ArtifactsHostMiddleware`)
  AND to the data path AND to the literal ``Origin: null``. The main origin,
  every other reader route (the cookie-authenticated comment, version and
  unlock writes keep refusing ``Origin: null``) and every real origin are
  untouched — they fall through to the app-wide middleware unchanged.

Registered in ``app/main.py`` just OUTSIDE ``CORSMiddleware`` (so a preflight
is answered before it can be rejected, and the response headers are set
after it ran) and INSIDE the artifacts-host rewrite (so the host tag is
already on the scope). Pure ASGI: it never buffers a body.
"""

from __future__ import annotations

import re

#: The reader's own path (before the ``/_pub`` rewrite) of every live-data
#: route: the manifest, one query, job status, refresh.
_DATA_PATH = re.compile(
    r"^/p/[^/]+/(?:data(?:/.*)?|fetch-progress|head|similar|prepared|prepared/state|presence/(?:ticket|visibility))$"
)

#: How long a browser may cache the preflight answer.
MAX_AGE_SECONDS = 600

_RUNTIME_MARKED_PATH = re.compile(r"^/p/[^/]+/data(?:/.*)?$")

_PREFLIGHT_HEADERS = [
    (b"access-control-allow-origin", b"null"),
    (b"access-control-allow-methods", b"GET, POST"),
    (b"access-control-allow-headers", b"authorization, content-type"),
    (b"access-control-max-age", str(MAX_AGE_SECONDS).encode()),
    (b"vary", b"Origin"),
    (b"content-length", b"0"),
    (b"cache-control", b"no-store"),
]

#: Response headers this middleware owns on a granted request; whatever an
#: inner layer (the app-wide CORS middleware) set for them is replaced.
_OWNED = {b"access-control-allow-origin", b"access-control-allow-credentials"}


def _header(scope, name: bytes) -> bytes | None:
    for key, value in scope.get("headers") or ():
        if key == name:
            return value
    return None


def is_sandboxed_data_request(scope) -> bool:
    """A request from a sandboxed document to the reader host's data routes."""
    from app.artifacts.access import artifacts_enabled

    if scope.get("type") != "http" or not scope.get("agnes_artifacts_host"):
        return False
    if not artifacts_enabled():
        return False
    path = scope.get("agnes_artifacts_original_path") or ""
    if not _DATA_PATH.match(path):
        return False
    origin = _header(scope, b"origin")
    return origin is not None and origin.strip().lower() == b"null"


class ReaderDataCorsMiddleware:
    """Answer ``Origin: null`` on ``/p/{share}/data*`` of the reader host."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if not is_sandboxed_data_request(scope):
            await self.app(scope, receive, send)
            return

        if scope["method"] == "OPTIONS" and _header(scope, b"access-control-request-method") is not None:
            preflight = list(_PREFLIGHT_HEADERS)
            if _RUNTIME_MARKED_PATH.match(scope.get("agnes_artifacts_original_path") or ""):
                preflight = [
                    (
                        key,
                        b"authorization, content-type, x-agnes-runtime"
                        if key == b"access-control-allow-headers"
                        else value,
                    )
                    for key, value in preflight
                ]
            await send({"type": "http.response.start", "status": 204, "headers": preflight})
            await send({"type": "http.response.body", "body": b""})
            return

        async def _send(message):
            if message["type"] == "http.response.start":
                headers = [(k, v) for k, v in message.get("headers") or () if k.lower() not in _OWNED]
                headers.append((b"access-control-allow-origin", b"null"))
                if not any(k.lower() == b"vary" and b"origin" in v.lower() for k, v in headers):
                    headers.append((b"vary", b"Origin"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, _send)


__all__ = ["MAX_AGE_SECONDS", "ReaderDataCorsMiddleware", "is_sandboxed_data_request"]
