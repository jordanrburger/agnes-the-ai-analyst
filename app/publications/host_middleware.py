"""Pure-ASGI middleware: route the publications host to the reader router.

Modelled on :class:`app.data_apps_subdomain.DataAppSubdomainMiddleware` — the
same "compare Host, tag the scope, rewrite the path, fall through to ordinary
routing" shape, and for the same reason: the reader serves streamed HTML, so
nothing here may buffer a body.

Why a path rewrite rather than a second FastAPI app: the reader routes must
share the app's dependency graph, exception handlers and middleware stack
(audit fallback, request ids, security headers) with everything else. Mounting
a sub-app would fork all of that. So the host is turned into a *prefix*: a
request for ``https://hub.example.com/p/abc`` becomes ``/_pub/p/abc``, which
``app/api/publications_reader.py`` owns.

Two invariants the rewrite buys, both test-enforced:

1. ``scope["agnes_publications_host"]`` is set ONLY by this middleware, and
   every reader route depends on it — so a caller on the MAIN host who types
   the internal prefix by hand gets ``404``, not a reader response. The
   prefix is an implementation detail, never a second door.
2. Any other path on the publications host simply does not match a route and
   answers ``404``. The main dashboard, ``/api/**``, ``/admin/**`` and the
   login flow are not reachable on the reader host at all — which is what
   makes "the reader host holds no session cookie" enforceable rather than
   aspirational.

The middleware is inert when ``publications.host`` is unset (the default), and
reads NO cookies: deciding identity is ``app/publications/reader_auth.py``'s
job, and doing any of it here would put it outside the routes' own gate.
"""

from __future__ import annotations

#: The internal path prefix the publications host is rewritten onto. Not a
#: public URL — the reader router's routes are unreachable under it on the
#: main host (see the module docstring).
INTERNAL_PREFIX = "/_pub"


def _host_of(scope) -> str:
    """The request's ``Host`` header, lowercased, port stripped, no trailing dot."""
    for key, value in scope.get("headers") or ():
        if key == b"host":
            return value.decode("latin-1").split(":")[0].strip().lower().rstrip(".")
    return ""


class PublicationsHostMiddleware:
    """Tag + rewrite requests whose ``Host`` is ``publications.host``."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            from app.instance_config import publications_config

            # `publications_config()` always returns a dict (see its
            # docstring); this middleware runs on EVERY request, including
            # `/healthz` and `/metrics`, so it relies on that rather than
            # re-guarding for None.
            host = (publications_config().get("host") or "").strip().lower().rstrip(".")
            if host and _host_of(scope) == host:
                scope = dict(scope)
                scope["agnes_publications_host"] = True
                # The path as the READER asked for it. The rewrite is not
                # reversible downstream (a publication route could itself
                # start with `/_pub`), and the handoff redirect has to hand
                # back a return URL in the reader's own terms.
                scope["agnes_publications_original_path"] = scope["path"]
                scope["path"] = INTERNAL_PREFIX + scope["path"]
        await self.app(scope, receive, send)


__all__ = ["INTERNAL_PREFIX", "PublicationsHostMiddleware"]
