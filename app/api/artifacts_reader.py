"""The artifacts host's reader router — spec §8, the security-critical half.

Everything here answers on a SECOND hostname (``artifacts.host``), which
:class:`app.artifacts.host_middleware.ArtifactsHostMiddleware` rewrites
onto the internal prefix ``/_pub``. Two consequences shape the whole module:

* **``/_pub`` is not a public URL.** Every route depends on
  :func:`_require_host_scope`, which answers ``404`` unless the middleware
  tagged the scope. A caller who types the prefix on the main origin gets
  nothing — the prefix is plumbing, never a second door into the reader.
* **The host holds no main-origin session.** Identity comes from
  ``app/artifacts/reader_auth.py`` (viewer cookie or PAT)
  and never from ``access_token``. See that module's docstring.

Response headers are the other half of the contract. Routes that carry AUTHOR
content are decorated with :func:`_content_route` and stamp
:func:`app.artifacts.headers.apply_content_headers`; everything else is
Agnes-authored chrome or JSON and stamps ``apply_chrome_headers``.
``tests/test_artifacts_headers.py`` walks the router and fails if a content
route is not marked, or a marked route does not carry the set — so the
decorator is a declaration with teeth, not a comment.

Streaming discipline: a head document can be 30 MiB, so it is streamed out of
the object store rather than buffered. The store's iterator is synchronous, so
each chunk crosses into a worker thread (``asyncio.to_thread``) and the whole
stream holds one slot of a per-process semaphore
(``artifacts.limits.max_concurrent_streams``) — without it, N concurrent
readers of large artifacts are N × 30 MiB of resident buffers and N blocked
threads. A client disconnect cancels the generator, whose ``finally`` closes
the store iterator; leaking those is how a process runs out of sockets.
"""

from __future__ import annotations

import asyncio
import functools
import html as html_mod
import itertools
import json
import logging
import mimetypes
import re
import secrets
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, WebSocket, WebSocketException
from fastapi import Path as FastAPIPath
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field
from starlette.datastructures import QueryParams
from starlette.requests import HTTPConnection

from app.artifacts import app_links, embed_support, pages, version_watch, viewer_links
from app.artifacts.access import artifacts_enabled, person_label
from app.artifacts.headers import (
    DESCRIBED_BY_LINK,
    GATE_CSP,
    apply_chrome_headers,
    apply_content_headers,
    apply_embed_headers,
    apply_player_headers,
    apply_static_headers,
    asset_origin_for,
    assets_source_for,
    embed_csp,
    embed_gate_csp,
    main_origin,
)
from app.artifacts.host_middleware import INTERNAL_PREFIX
from app.artifacts.reader_auth import (
    HANDOFF_NONCE_COOKIE,
    HANDOFF_NONCE_TTL_SECONDS,
    HANDOFF_RETURN_COOKIE,
    PASSAGE_RETURN_COOKIE,
    VIEWER_COOKIE,
    AccessRequestable,
    DataContext,
    HandoffRequired,
    HandoffUnavailable,
    OriginRefused,
    PasswordChallenge,
    ReaderChallenge,
    ReaderContext,
    cookie_name,
    csrf_ok,
    data_token_ttl,
    decode_return_cookie,
    delete_reader_cookie,
    encode_return_cookie,
    mint_csrf,
    mint_data_token,
    passage_fragment,
    render_bound,
    renew_data_token,
    resolve_reader_context,
    resolve_space_context,
    safe_return_path,
    set_csrf_cookie,
    set_reader_cookie,
    space_reader_enabled,
    unlock_cookie_name,
    verify_data_token,
    verify_data_token_or_public_snapshot,
    view_as_read_only_error,
    view_as_refresh_refused,
)
from app.file_response import DisconnectAwareFileResponse
from app.instance_config import get_instance_brand_short
from src.artifacts import (
    covers,
    engagement,
    lifecycle,
    original_dates,
    previews,
    recent_opens,
    refresh_timing,
    row_cap,
    usage_telemetry,
    verified_metrics,
)
from src.artifacts.code_review import (
    as_seen_at,
    reader_version,
    reader_version_if_behind,
    reader_view,
    readers_message,
)
from src.artifacts.data_reads import read_once_per_request
from src.artifacts.errors import ArtifactError, NotFound, StoreUnavailable
from src.artifacts.pages import resolve_page
from src.artifacts.secrets import (
    DEFAULT_COOKIE_TTL_SECONDS,
    handoff_key,
    mint_unlock_cookie,
    mint_viewer_cookie,
    nonce_hash,
    password_active,
    verify_secret,
)
from src.artifacts.store_probe import classify_error, is_store_failure
from src.artifacts.utm import parse_utm, utm_query
from src.audit_helpers import WindowedAuditGate, log_safe
from src.product_events import emit as product_events

log = logging.getLogger(__name__)

_VIEW_AUDIT_GATE = WindowedAuditGate(window_s=900)

#: Everything ``GET /_static/{name}`` will serve, and nothing else. An
#: allowlist rather than a sanitised join: the vendored directory holds files
#: an artifact has no business fetching, and "no path escapes the root" is a
#: weaker claim than "only these seven names exist".
_STATIC_FILES: dict[str, tuple[str, str]] = {
    "mermaid.min.js": ("vendor/mermaid.min.js", "application/javascript; charset=utf-8"),
    "highlight.min.js": ("vendor/highlight.min.js", "application/javascript; charset=utf-8"),
    "highlight.min.css": ("vendor/highlight.min.css", "text/css; charset=utf-8"),
    "chart.umd.min.js": ("vendor/chart.umd.min.js", "application/javascript; charset=utf-8"),
    "echarts.min.js": ("vendor/echarts.min.js", "application/javascript; charset=utf-8"),
    "d3.min.js": ("vendor/d3.min.js", "application/javascript; charset=utf-8"),
    "topojson-client.min.js": ("vendor/topojson-client.min.js", "application/javascript; charset=utf-8"),
    "world-countries-110m.js": ("vendor/world-countries-110m.js", "application/javascript; charset=utf-8"),
    "tabulator.min.js": ("vendor/tabulator.min.js", "application/javascript; charset=utf-8"),
    "tabulator.min.css": ("vendor/tabulator.min.css", "text/css; charset=utf-8"),
    "three.iife.min.js": ("vendor/three.iife.min.js", "application/javascript; charset=utf-8"),
    "katex.min.js": ("vendor/katex.min.js", "application/javascript; charset=utf-8"),
    "katex-auto-render.min.js": ("vendor/katex-auto-render.min.js", "application/javascript; charset=utf-8"),
    "katex.min.css": ("vendor/katex.min.css", "text/css; charset=utf-8"),
    "cytoscape.min.js": ("vendor/cytoscape.min.js", "application/javascript; charset=utf-8"),
    "anime.umd.min.js": ("vendor/anime.umd.min.js", "application/javascript; charset=utf-8"),
    "rough.min.js": ("vendor/rough.min.js", "application/javascript; charset=utf-8"),
    "reader-menu.js": ("artifacts/reader-menu.js", "application/javascript; charset=utf-8"),
    "space-map.js": ("artifacts/space-map.js", "application/javascript; charset=utf-8"),
    "space-reader.js": ("artifacts/space-reader.js", "application/javascript; charset=utf-8"),
    "read-notice.js": ("artifacts/read-notice.js", "application/javascript; charset=utf-8"),
    "passage.js": ("artifacts/passage.js", "application/javascript; charset=utf-8"),
    "scroll-wake.js": ("artifacts/scroll-wake.js", "application/javascript; charset=utf-8"),
    "engagement.js": ("artifacts/engagement.js", "application/javascript; charset=utf-8"),
    "presence.js": ("artifacts/presence.js", "application/javascript; charset=utf-8"),
    "version-watch.js": ("artifacts/version-watch.js", "application/javascript; charset=utf-8"),
    "review-helper.js": ("artifacts/review-helper.js", "application/javascript; charset=utf-8"),
    "view-bridge.js": ("artifacts/view-bridge.js", "application/javascript; charset=utf-8"),
    "guest-reader.js": ("artifacts/guest-reader.js", "application/javascript; charset=utf-8"),
    "guest-reader.css": ("artifacts/guest-reader.css", "text/css; charset=utf-8"),
    "guest-theme.js": ("artifacts/guest-theme.js", "application/javascript; charset=utf-8"),
    "style-custom.css": ("style-custom.css", "text/css; charset=utf-8"),
    "design-tokens.css": ("css/design-tokens.css", "text/css; charset=utf-8"),
    "color-scales.css": ("css/color-scales.css", "text/css; charset=utf-8"),
    "look-next.css": ("css/look-next.css", "text/css; charset=utf-8"),
    "color-roles.css": ("css/color-roles.css", "text/css; charset=utf-8"),
    "guest-frame.js": ("artifacts/guest-frame.js", "application/javascript; charset=utf-8"),
    "guest-drafts.js": ("artifacts/guest-drafts.js", "application/javascript; charset=utf-8"),
    "ask-helper.js": ("artifacts/ask-helper.js", "application/javascript; charset=utf-8"),
    "embeds.js": ("artifacts/embeds.js", "application/javascript; charset=utf-8"),
    "review-embed.js": ("artifacts/review-embed.js", "application/javascript; charset=utf-8"),
    "marked.min.js": ("vendor/marked.min.js", "application/javascript; charset=utf-8"),
    "markdown-safe.js": ("js/components/markdown_safe.js", "application/javascript; charset=utf-8"),
    "review.js": ("artifacts/review.js", "application/javascript; charset=utf-8"),
    "when.js": ("artifacts/when.js", "application/javascript; charset=utf-8"),
    "respond.js": ("artifacts/respond.js", "application/javascript; charset=utf-8"),
    "agnes-artifact.js": ("artifacts/agnes-artifact.js", "application/javascript; charset=utf-8"),
    "agnes-components.js": ("artifacts/agnes-components.js", "application/javascript; charset=utf-8"),
    "gate.js": ("artifacts/gate.js", "application/javascript; charset=utf-8"),
    "embed-gate.js": ("artifacts/embed-gate.js", "application/javascript; charset=utf-8"),
    "embed-diff.js": ("artifacts/embed-diff.js", "application/javascript; charset=utf-8"),
    "preview-scheme.js": ("artifacts/preview-scheme.js", "application/javascript; charset=utf-8"),
    "visual-diff.js": ("artifacts/visual-diff.js", "application/javascript; charset=utf-8"),
    "review.css": ("artifacts/review.css", "text/css; charset=utf-8"),
    "menu.css": ("artifacts/menu.css", "text/css; charset=utf-8"),
    "slide-model.js": ("artifacts/slide-model.js", "application/javascript; charset=utf-8"),
    "present.js": ("artifacts/present.js", "application/javascript; charset=utf-8"),
    "present.css": ("artifacts/present.css", "text/css; charset=utf-8"),
    "status-bar.js": ("artifacts/status-bar.js", "application/javascript; charset=utf-8"),
    "status-bar.css": ("artifacts/status-bar.css", "text/css; charset=utf-8"),
}

_STATIC_ROOT = Path(__file__).resolve().parent.parent / "web" / "static"
_VENDORED_STATIC_PREFIX = "vendor/"

#: The bundled design-system fonts directory and the name pattern served out
#: of it: the generated ``fonts.css`` stylesheet, plus ``<family>/<file>.woff2``
#: -- lowercase, hyphenated names only, matching how the fonts were vendored.
#: An allowlist by PATTERN rather than a hand-listed dict, because there are
#: 30+ files across 9 families and a new family should not need a code
#: change here; still realpath-contained below so a name that matches the
#: pattern cannot escape the directory.
_FONTS_ROOT = _STATIC_ROOT / "artifacts" / "fonts"
_FONT_WOFF2_RE = re.compile(r"^[a-z0-9-]+/[a-z0-9-]+\.woff2$")

#: ``{a}..{b}`` — the diff spec, as one path segment so a reader can type it.
_DIFF_RE = re.compile(r"^(?P<a>\d{1,9})\.\.(?P<b>\d{1,9})$")


# ---------------------------------------------------------------------------
# error translation + content marking
# ---------------------------------------------------------------------------


def _wants_html(request: Request) -> bool:
    """Whether to answer a challenge with a page rather than JSON.

    A browser navigation sends ``Accept: text/html,…``; ``fetch`` and every
    CLI/agent client do not. The distinction matters because a redirect is
    useless to a machine and a JSON body is useless to a reader.
    """
    return "text/html" in (request.headers.get("accept") or "")


#: Routes whose body is a DOCUMENT a person or an assistant opens from a
#: link, as opposed to a JSON API. Only these answer a challenged caller who
#: did not ask for JSON with Markdown instructions; a JSON route keeps its
#: JSON error for any client that did not ask for HTML, so ``fetch`` callers
#: (the reader menu, the review page) and API clients see no change.
_ACCESS_REQUEST_ENDPOINTS = frozenset(
    {
        "head_document",
        "review",
        "reader_page",
        "reader_page_version",
        "reader_pages",
        "reader_page_versions",
        "reader_space_map",
        "one_version",
        "versions",
        "diff",
    }
)

_DOCUMENT_ENDPOINTS = frozenset(
    {
        "head_document",
        "reader_space_map",
        "raw_document",
        "one_version",
        "version_embed",
        "review_frame",
        "guest_frame",
        "review",
        "source",
        "export_markdown",
        "sheet_workbook",
        "reader_page",
        "reader_page_version",
        "reader_page_raw",
        "reader_page_version_raw",
        "reader_page_markdown",
    }
)


def _challenge_format(request: Request, *, document: bool) -> str:
    """How to answer a challenged caller: ``json``, ``html`` or ``markdown``.

    Explicit JSON wins (backward compatible with every API client that
    asks for it). ``text/html`` is a page. Everything else — ``curl``, an
    agent's HTTP tool, ``text/markdown``, ``*/*`` — gets Markdown on a
    document route, because that is the reader most likely holding a bare
    share link: a model that needs sentences, not an error code.
    """
    accept = (request.headers.get("accept") or "").lower()
    if "application/json" in accept:
        return "json"
    if "text/html" in accept:
        return "html"
    if document or "text/markdown" in accept or "text/plain" in accept:
        return "markdown"
    return "json"


def _instructions(share_id: str, reason: str) -> str:
    from app.instance_config import get_instance_name, get_public_url

    return pages.ai_access_instructions(
        share_id,
        reason=reason,
        main_url=get_public_url(),
        reader_base=_host_origin(),
        instance_name=get_instance_name(),
    )


def _markdown_challenge(body: str, status_code: int) -> Response:
    response = PlainTextResponse(body, status_code=status_code, media_type="text/markdown; charset=utf-8")
    apply_chrome_headers(response)
    response.headers["link"] = DESCRIBED_BY_LINK
    return response


class _ReaderRoute(APIRoute):
    """Translate the reader's typed failures into responses, in one place.

    The alternative — a ``try/except`` in each of ~30 handlers — is where a
    ``password_required`` starts answering ``401`` on one route and ``403`` on
    another. :class:`src.artifacts.errors.ArtifactError` already carries
    its status (see that module), so this only has to render it.
    """

    def get_route_handler(self):
        original = super().get_route_handler()
        document = getattr(self.endpoint, "__name__", "") in _DOCUMENT_ENDPOINTS
        embed = getattr(self.endpoint, "__name__", "") == "version_embed"

        always_served = getattr(self.endpoint, "__name__", "") == "health"

        async def handler(request: Request) -> Response:
            try:
                if request.scope.get("agnes_artifacts_host") and not always_served and not artifacts_enabled():
                    raise NotFound("artifacts are disabled")
                return await original(request)
            except AccessRequestable as challenge:
                if (
                    request.method == "GET"
                    and getattr(self.endpoint, "__name__", "") in _ACCESS_REQUEST_ENDPOINTS
                    and _challenge_format(request, document=True) == "html"
                ):
                    response = RedirectResponse(
                        f"{main_origin()}/artifacts-access?share={quote(challenge.share_id, safe='')}",
                        status_code=302,
                    )
                    apply_chrome_headers(response)
                    return response
                return _artifact_error_response(request, NotFound("no such artifact"), document=document)
            except HandoffRequired as challenge:
                if embed and _challenge_format(request, document=True) == "html":
                    return _embed_gate_response(request, challenge.share_id, "sign_in")
                return _handoff_response(request, challenge, document=document)
            except PasswordChallenge as challenge:
                if embed and _challenge_format(request, document=True) == "html":
                    return _embed_gate_response(request, challenge.share_id, "password")
                return _password_response(request, challenge, document=document)
            except HandoffUnavailable as challenge:
                response = JSONResponse({"error": challenge.detail, "hint": challenge.hint}, status_code=503)
                apply_chrome_headers(response)
                return response
            except OriginRefused as challenge:
                response = JSONResponse({"error": challenge.detail}, status_code=403)
                apply_chrome_headers(response)
                return response
            except ArtifactError as exc:
                return _artifact_error_response(request, exc, document=document)
            except Exception as exc:
                if not is_store_failure(exc):
                    raise
                log.warning(
                    "artifacts store failure on %s: %s (%s)",
                    request.url.path,
                    classify_error(exc),
                    type(exc).__name__,
                )
                return _artifact_error_response(
                    request,
                    StoreUnavailable("the artifact store is unavailable; try again shortly"),
                    document=document,
                )

        return handler


def _artifact_error_response(request: Request, exc: ArtifactError, *, document: bool) -> Response:
    if request.method == "GET" and _challenge_format(request, document=document) == "html":
        return reader_error_response(request, exc.status, exc.message)
    response = JSONResponse(exc.as_dict(), status_code=exc.status)
    apply_chrome_headers(response)
    return response


def reader_error_response(request: Request, status_code: int, message: str = "") -> Response:
    """The reader host's HTML error page, with the host's own headers.

    Also used by the app-wide HTTP-exception handler for any error raised on
    this host outside a reader route (``app/main.py``): the main origin's
    error page links stylesheets and scripts this host does not serve.
    """
    response = HTMLResponse(
        pages.error_page(
            status_code, message, signed_in=bool(request.cookies.get(cookie_name(request, VIEWER_COOKIE)))
        ),
        status_code=status_code,
    )
    apply_chrome_headers(response)
    response.headers["content-security-policy"] = GATE_CSP
    return response


router = APIRouter(prefix=INTERNAL_PREFIX, include_in_schema=False, route_class=_ReaderRoute)

#: Endpoints that carry author content. Populated by :func:`_content_route` at
#: import time and transferred onto the registered routes by
#: :func:`_mark_content_routes` at the bottom of the module — a decorator
#: cannot see its own ``APIRoute``, which is created by ``router.get(...)``
#: one line above it.
_CONTENT_ENDPOINTS: set[Any] = set()


def _content_route(func):
    """Declare "this route's body is author-controlled HTML"."""
    _CONTENT_ENDPOINTS.add(func)
    return func


def _require_host_scope(request: HTTPConnection) -> None:
    """404 unless the artifacts-host middleware tagged this request.

    The whole reachability story of ``/_pub`` rests on this one dependency.
    """
    if not request.scope.get("agnes_artifacts_host"):
        if request.scope.get("type") == "websocket":
            raise WebSocketException(code=1008)
        raise HTTPException(status_code=404, detail={"error": "not_found"})


def _host() -> str:
    from app.instance_config import artifacts_config

    return (artifacts_config().get("host") or "").strip().lower().rstrip(".")


def _host_origin() -> str:
    from app.instance_config import artifacts_origin

    return artifacts_origin(_host())


def _service():
    from src.artifacts.service import service

    return service()


def live_data_dependency(request: Request):
    """The :class:`~src.artifacts.live_data.LiveDataService` the data routes use.

    A dependency rather than a direct call so a test can inject a double
    without standing up an analytics DuckDB, a table registry and a bucket
    (``tests/test_artifacts_data_routes.py`` overrides exactly this).
    """
    from src.artifacts.ledger_access import attribute
    from src.artifacts.live_data import live_data_service

    return attribute(live_data_service(), ledger_consumer(request))


_LEDGER_CONSUMERS_BY_ROUTE = (
    ("/numbers", "numbers_page"),
    ("/prepared", "prepared_numbers"),
    ("/data/refresh", "refresh_viewer"),
    ("/data/auto-refresh", "refresh_viewer"),
)


def ledger_consumer(request: Request) -> str:
    path = str(getattr(request.scope.get("route"), "path", "") or "")
    return next((consumer for marker, consumer in _LEDGER_CONSUMERS_BY_ROUTE if marker in path), "reader_snapshot")


_LIVE = Depends(live_data_dependency)


def _data(request: Request, share_id: str) -> DataContext:
    context = verify_data_token(request, share_id)
    refresh_timing.token_checked(request)
    return context


_DATA = Depends(_data)


def _data_read(request: Request, share_id: str) -> DataContext:
    return verify_data_token_or_public_snapshot(request, share_id)


#: The two READ-ONLY data routes also answer an anonymous reader of a
#: published public snapshot; refresh and job status never do.
_DATA_READ = Depends(_data_read)


def _reader(need: str = "read"):
    """Dependency factory: the :class:`ReaderContext` for ``{share_id}``."""

    def _dep(request: Request, share_id: str) -> ReaderContext:
        return resolve_reader_context(request, share_id, need=need)

    _dep.__qualname__ = f"_reader.<locals>._dep[{need}]"
    return _dep


#: Module-level singletons rather than ``Depends(_reader("read"))`` inline in
#: each signature: a call in a default argument is evaluated once at import
#: anyway, and writing it inline trips ruff's B008 on every route.
_READ = Depends(_reader("read"))
_META = Depends(_reader("meta"))


# ---------------------------------------------------------------------------
# challenge responses
# ---------------------------------------------------------------------------


#: On every "bring an identity" 401 (RFC 9110 requires the header on a 401).
#: ``Bearer`` never makes a browser open a credentials dialog.
_WWW_AUTHENTICATE = 'Bearer realm="agnes-artifacts"'


def _handoff_response(
    request: Request, challenge: HandoffRequired, *, document: bool = False, return_to: str | None = None
) -> Response:
    """Start the one-time handoff, or tell the caller how to get in.

    Three answers, by who is asking (:func:`_challenge_format`):

    * any HTML client — a ``401`` sign-in page. In a person's browser its
      script continues into the handoff at once (what used to be a ``302``).
      Without script (an assistant's fetcher)
      it is a Sign-in button plus a visible "For AI assistants" section;
    * explicit JSON — the ``401 authentication_required`` body, unchanged;
    * anything else on a document route — ``401`` Markdown instructions.

    The nonce cookie and the handoff URL are one act: the URL carries
    ``sha256(nonce)`` and only the browser holding the cookie can redeem the
    code the main origin will mint — so the sign-in page sets it too.
    """
    response: Response
    fmt = _challenge_format(request, document=document)
    if fmt == "markdown":
        response = _markdown_challenge(_instructions(challenge.share_id, "sign_in"), 401)
        response.headers["www-authenticate"] = _WWW_AUTHENTICATE
        return response
    if fmt == "json":
        response = JSONResponse(
            {
                "error": "authentication_required",
                "message": challenge.detail,
                "hint": "send an Authorization: Bearer <PAT> header, or open this link in a browser",
            },
            status_code=401,
        )
        apply_chrome_headers(response)
        response.headers["www-authenticate"] = _WWW_AUTHENTICATE
        return response
    response = HTMLResponse(
        pages.sign_in_page(
            challenge.share_id,
            sign_in_url=challenge.location,
            instructions=_instructions(challenge.share_id, "sign_in"),
            passage_cookie=cookie_name(request, PASSAGE_RETURN_COOKIE),
        ),
        status_code=401,
    )
    response.headers["www-authenticate"] = _WWW_AUTHENTICATE
    set_reader_cookie(
        response,
        request,
        HANDOFF_NONCE_COOKIE,
        challenge.nonce,
        max_age=HANDOFF_NONCE_TTL_SECONDS,
        httponly=True,
        samesite="lax",
    )
    # Remember where the reader was going, so the handoff lands on the page
    # they opened (a review page, a version, its query) rather than the
    # document root. Re-validated on redemption; a path this rule refuses is
    # simply not remembered, and a stale one from an earlier flow is cleared.
    # The host middleware routes under INTERNAL_PREFIX; the browser's URL
    # never carried it.
    path = request.url.path
    if path.startswith(INTERNAL_PREFIX + "/"):
        path = path[len(INTERNAL_PREFIX) :]
    target = return_to or path + (f"?{request.url.query}" if request.url.query else "")
    encoded = encode_return_cookie(target, challenge.share_id)
    if encoded is not None:
        set_reader_cookie(
            response,
            request,
            HANDOFF_RETURN_COOKIE,
            encoded,
            max_age=HANDOFF_NONCE_TTL_SECONDS,
            httponly=True,
            samesite="lax",
        )
    else:
        delete_reader_cookie(response, request, HANDOFF_RETURN_COOKIE)
    apply_chrome_headers(response)
    response.headers["content-security-policy"] = GATE_CSP
    return response


def _with_passage(request: Request, target: str, share_id: str) -> str:
    fragment = passage_fragment(request.cookies.get(cookie_name(request, PASSAGE_RETURN_COOKIE)), share_id)
    return target + "#" + fragment if fragment else target


def _spend_passage(response: Response, request: Request) -> None:
    if cookie_name(request, PASSAGE_RETURN_COOKIE) in request.cookies:
        delete_reader_cookie(response, request, PASSAGE_RETURN_COOKIE)


def _password_response(request: Request, challenge: PasswordChallenge, *, document: bool = False) -> Response:
    """The unlock form for a browser, instructions or JSON for a machine.

    Same negotiation as :func:`_handoff_response`; the unlock form (with its
    "For AI assistants" section) is the answer to every HTML client, because
    unlike the handoff there is nothing to redirect to.
    """
    response: Response
    fmt = _challenge_format(request, document=document)
    if fmt == "markdown":
        return _markdown_challenge(_instructions(challenge.share_id, "password"), 401)
    if fmt == "json":
        response = JSONResponse(
            {
                "error": "password_required",
                "message": "this artifact is password-protected",
                "hint": "send the password in the X-Artifact-Password header",
            },
            status_code=401,
        )
        apply_chrome_headers(response)
        return response
    token = mint_csrf(request)
    path = request.scope.get("agnes_artifacts_original_path", request.url.path)
    candidate = (
        getattr(request.state, "artifact_unlock_next", None) or request.query_params.get("next")
        if path.endswith("/unlock")
        else path
    )
    if candidate == path and request.url.query:
        candidate += "?" + request.url.query
    next_path = _unlock_return_path(candidate, challenge.share_id) or ""
    response = HTMLResponse(
        pages.unlock_page(
            challenge.share_id,
            challenge.error,
            csrf_token=token,
            base_url=_host_origin(),
            instructions=_instructions(challenge.share_id, "password"),
            next_path=next_path,
            passage_cookie=cookie_name(request, PASSAGE_RETURN_COOKIE),
        ),
        status_code=401,
    )
    set_csrf_cookie(response, request, token)
    apply_chrome_headers(response)
    response.headers["content-security-policy"] = GATE_CSP
    _allow_own_form_origin(response)
    return response


def _unlock_return_path(candidate: str | None, share_id: str) -> str | None:
    path, _, query = (candidate or "").partition("?")
    params = QueryParams(query)
    lang = viewer_links.lang_from(params)
    if space_reader_enabled():
        whole = safe_return_path(candidate, share_id)
        if whole:
            return safe_return_path(viewer_links.with_lang(viewer_links.without_lang(whole), lang), share_id)
    kept = utm_query(parse_utm(params))
    if viewer_links.screen_from(params):
        kept = f"{kept}&refresh=auto" if kept else "refresh=auto"
    kept = viewer_links.with_lang(f"?{kept}" if kept else "", lang).removeprefix("?")
    return safe_return_path(f"{path}?{kept}", share_id) if kept else None


def _allow_own_form_origin(response: Response) -> None:
    """Let this page's own form POST carry its ``Origin``.

    The chrome headers set ``Referrer-Policy: no-referrer``, and under that
    policy a browser sends ``Origin: null`` on a form submission — even a
    same-origin one (Fetch, "serializing a request origin"). The reader
    host refuses every ``Origin: null`` write (``OriginRefused``, spec §8.1),
    so the unlock form was refused on every real browser: the reader got the
    403 page with no styles instead of the document. ``same-origin`` sends
    the origin (and a referrer) to this host only, never to another site.
    """
    response.headers["referrer-policy"] = "same-origin"


def _embed_gate_response(request: Request, share_id: str, reason: str) -> Response:
    """The ``401`` a browser gets for an embed it may not read yet.

    Framable by the main origin (so the modal can learn why the frame is
    empty) and nothing else; no handoff nonce is set, because a sign-in that
    starts inside a frame lands on the main origin's handoff page, which
    refuses to be framed. The reader signs in by opening the artifact once.
    """
    parent = main_origin()
    status = 404 if reason in ("unavailable", "no_access") else 401
    response = HTMLResponse(pages.embed_gate_page(share_id, reason=reason, parent_origin=parent), status_code=status)
    if reason == "sign_in":
        response.headers["www-authenticate"] = _WWW_AUTHENTICATE
    apply_embed_headers(response, csp=embed_gate_csp(asset_origin_for(request), parent), parent_origin=parent)
    return response


# ---------------------------------------------------------------------------
# streaming
# ---------------------------------------------------------------------------

_stream_gate: dict[str, Any] = {"limit": 0, "semaphore": None}


def _stream_semaphore() -> asyncio.Semaphore:
    """One semaphore per process, rebuilt when the configured limit changes.

    The limit is read per call rather than frozen at import; rebuilding on
    change is safe because an in-flight stream holds a reference to the
    semaphore it acquired.
    """
    from app.instance_config import artifacts_limits

    limit = max(1, int(artifacts_limits()["max_concurrent_streams"]))
    if _stream_gate["semaphore"] is None or _stream_gate["limit"] != limit:
        _stream_gate["limit"] = limit
        _stream_gate["semaphore"] = asyncio.Semaphore(limit)
    return _stream_gate["semaphore"]


def _chain(iterator: Iterator[bytes], tail: bytes) -> Iterator[bytes]:
    """The document's bytes, then one appended tag (spec §8.5).

    A generator, not a concatenation: appending must not mean materialising
    30 MiB in order to add 90 bytes to the end of it.
    """

    def _gen() -> Iterator[bytes]:
        yield from iterator
        yield tail

    return _gen()


async def _bounded(iterator: Iterator[bytes]):
    """Drive a synchronous store iterator, under the concurrency limit.

    ``next()`` on the object-store iterator does network I/O, so it goes to a
    worker thread; doing it inline would block the event loop for the whole
    document. The ``finally`` closes the iterator on ANY exit — including the
    ``CancelledError`` Starlette raises when the client goes away mid-stream,
    which is the common case for a large document and the one that leaks a
    connection if it is not handled.
    """
    semaphore = _stream_semaphore()
    acquired = False
    try:
        await semaphore.acquire()
        acquired = True
        while True:
            chunk = await asyncio.to_thread(next, iterator, None)
            if chunk is None:
                break
            yield chunk
    finally:
        close = getattr(iterator, "close", None)
        if callable(close):
            try:
                close()
            except Exception:  # pragma: no cover - a closed generator may re-raise
                log.debug("artifact stream iterator close failed", exc_info=True)
        if acquired:
            semaphore.release()


#: How much of a document is read before deciding where the AI hints go.
#: ``<head>`` is in the first few hundred bytes of any real document; the
#: cap only bounds the buffering for one that has none.
_HEAD_SNIFF_BYTES = 16 * 1024

#: Markers checked in this order, most specific first. ``<head``/``<html``
#: must be followed by whitespace, ``>`` or ``/`` so ``<header>`` never
#: matches -- see `_bounded_open_end`. Plain bytes, not compiled patterns:
#: the three regexes this replaced (``<head(?=[\s>/])[^>]*>`` etc.) went
#: quadratic on a buffer with no closing ``>`` (an unremarkable shape for the
#: first `_HEAD_SNIFF_BYTES` of a document with none), because every
#: occurrence of the opener triggered a fresh scan to the end of the buffer
#: before the whole match attempt failed, and `.search()` retried at the
#: next occurrence. `_with_head_snippet` runs this on every streamed
#: document, including on GET /p/{share_id}, reachable by anonymous link
#: holders. `re`'s bytes-pattern ``IGNORECASE`` only ever folds ASCII
#: letters (bytes have no wider case-folding concept), so ``bytes.lower()``
#: is exactly equivalent here -- unlike the ``str`` patterns elsewhere in
#: this sweep, there is no Unicode look-alike to preserve.
_HEAD_MARKER = b"<head"
_HTML_MARKER = b"<html"
_DOCTYPE_MARKER = b"<!doctype"
_OPEN_BOUNDARY = b" \t\n\r\x0b\x0c>/"


def _bounded_open_end(prefix: bytes, prefix_lower: bytes, marker_lower: bytes) -> int | None:
    """Position right after the ``>`` of the first ``marker_lower``
    occurrence in ``prefix_lower`` whose next byte is one of
    :data:`_OPEN_BOUNDARY`, or ``None`` if there is no such occurrence.

    An occurrence that fails the boundary check (``<header``) is not this
    marker; the scan keeps looking for a LATER one instead of bailing out --
    that failure says nothing about occurrences elsewhere. But once an
    occurrence DOES pass the boundary check and still finds no ``>``
    anywhere after it, no later occurrence can either (its own search window
    for ``>`` is a subset), so this returns ``None`` immediately rather than
    retrying -- this is the property that keeps the scan linear.
    """
    pos = 0
    while True:
        idx = prefix_lower.find(marker_lower, pos)
        if idx == -1:
            return None
        after = idx + len(marker_lower)
        if after < len(prefix) and prefix[after : after + 1] in _OPEN_BOUNDARY:
            gt = prefix.find(b">", after)
            return gt + 1 if gt != -1 else None
        pos = idx + 1


def _doctype_open_end(prefix: bytes, prefix_lower: bytes) -> int | None:
    """Position right after the ``>`` of the doctype marker, or ``None``.

    No boundary check on this one (the old pattern had none either), so the
    first occurrence is the only one that can ever matter: found or not,
    checking a later one would look at the very same, or a smaller, ``>``
    search window.
    """
    idx = prefix_lower.find(_DOCTYPE_MARKER)
    if idx == -1:
        return None
    gt = prefix.find(b">", idx + len(_DOCTYPE_MARKER))
    return gt + 1 if gt != -1 else None


def _insertion_point(prefix: bytes) -> int:
    prefix_lower = prefix.lower()
    open_end = _bounded_open_end(prefix, prefix_lower, _HEAD_MARKER)
    if open_end is None:
        open_end = _bounded_open_end(prefix, prefix_lower, _HTML_MARKER)
    if open_end is None:
        open_end = _doctype_open_end(prefix, prefix_lower)
    return open_end if open_end is not None else 0


_PAPER_SNIPPET = b"<style>:where(html){background:#fff;color-scheme:light}</style>"
_DARK_AWARE = re.compile(rb"color-scheme|/ds/[^\"'\s]+/css", re.IGNORECASE)


def _with_head_snippet(iterator: Iterator[bytes], snippet: bytes, *, paper: bool = False) -> Iterator[bytes]:
    """The document with ``snippet`` spliced in right after ``<head>``.

    The one place the reader looks inside the author's bytes, and only as far
    as :data:`_HEAD_SNIFF_BYTES`: after ``<head>``, else after ``<html>``,
    else after the doctype (a ``<link>``/``<meta>`` there still lands in the
    implied head), else at the very top — never BEFORE a doctype, which
    would drop the page into quirks mode. The stored object is untouched and
    ``/raw`` stays byte-exact; this is the response, not the artifact.
    """

    def _gen() -> Iterator[bytes]:
        try:
            buffered = b""
            exhausted = False
            while len(buffered) < _HEAD_SNIFF_BYTES:
                chunk = next(iterator, None)
                if chunk is None:
                    exhausted = True
                    break
                buffered += chunk
            at = _insertion_point(buffered)
            extra = _PAPER_SNIPPET if paper and not _DARK_AWARE.search(buffered) else b""
            yield buffered[:at] + snippet + extra + buffered[at:]
            if not exhausted:
                yield from iterator
        finally:
            close = getattr(iterator, "close", None)
            if callable(close):
                close()

    return _gen()


def _document_scripts() -> bytes:
    return (pages.passage_script_tag() + pages.scroll_wake_script_tag()).encode("utf-8")


def _ai_snippet(ctx: ReaderContext, number: int | None) -> bytes:
    """The AI-assistant comment + relations for one served document.

    Independent of the reader-menu opt-out: the menu is a UI choice, while
    an assistant handed the link has no other way to learn what it holds.
    """
    return (pages.ai_head_snippet(str(ctx.artifact["share_id"]), number) + pages.favicon_link()).encode("utf-8")


def _anonymous_may_read(artifact: dict) -> bool:
    from app.artifacts.access import public_link_active
    from app.instance_config import artifacts_config

    return (
        public_link_active(artifact)
        and artifacts_config().get("external_access") != "deny"
        and not password_active(artifact)
        and artifact.get("status") != "trashed"
        and artifact.get("head_version") is not None
    )


def preview_tags(artifact: dict, *, og_url: str | None = None) -> list[tuple[str, str]]:
    from app.instance_config import get_instance_name

    origin = _host_origin()
    if not origin or not _anonymous_may_read(artifact):
        return []
    row = _service().cover_row(artifact, audience=previews.PUBLIC)
    ext = covers.cover_extension(row)
    base = f"{origin}/p/{artifact['share_id']}"
    image = f"{base}/cover.{ext}?h={covers.cover_hash(row)}"
    summary = " ".join(str(row.get("head_summary") or "").split())[: covers.CARD_SUMMARY_CHARS]
    width, height = covers.cover_size(row)
    return [
        ("og:title", str(artifact.get("title") or "")),
        ("og:description", summary),
        ("og:url", og_url or base),
        ("og:image", image),
        ("og:image:width", str(width)),
        ("og:image:height", str(height)),
        ("og:image:type", covers.content_type_for_key(f"x.{ext}")),
        ("og:type", "article"),
        ("og:site_name", get_instance_name()),
        ("twitter:card", "summary_large_image"),
        ("twitter:image", image),
    ]


def meta_tags_html(tags: list[tuple[str, str]]) -> str:
    lines = []
    for name, value in tags:
        if not value:
            continue
        attribute = "name" if name.startswith("twitter:") else "property"
        lines.append(
            "<meta "
            + attribute
            + '="'
            + html_mod.escape(name, quote=True)
            + '" content="'
            + html_mod.escape(value, quote=True)
            + '">\n'
        )
    return "".join(lines)


def _share_url(artifact: dict) -> str | None:
    from app.instance_config import artifacts_config
    from src.artifacts.service import share_url_for

    return share_url_for(artifact, artifacts_config())


def _preview_snippet(ctx: ReaderContext) -> bytes:
    return meta_tags_html(preview_tags(ctx.artifact)).encode("utf-8")


def _linked(stream: Iterator[bytes], artifact: dict | None, source_type: str | None) -> Iterator[bytes]:
    from src.artifacts import page_links

    if source_type not in ("markdown", "html"):
        return stream

    return page_links.rewrite_stream(stream, page_links.resolver_for(artifact, _service()))


def _delivered(
    stream: Iterator[bytes], ctx: ReaderContext, number: int | None, page_id: str | None = None
) -> Iterator[bytes]:
    from app.artifacts import asset_delivery
    from src.artifacts.pages import home_page_id

    return asset_delivery.delivered(
        stream, ctx, page_id=page_id or home_page_id(ctx.artifact_id), revision=None if number is None else int(number)
    )


def _version_source(ctx: ReaderContext, number: int) -> str | None:
    row = _service().repo.get_version(ctx.artifact_id, number)
    return (row or {}).get("source_type")


def _document_response(
    iterator: Iterator[bytes],
    *,
    request: Request,
    tail: bytes | None = None,
    frame: bool = False,
    head: bytes | None = None,
    embeds: embed_support.EmbedPlan | None = None,
) -> StreamingResponse:
    if head:
        iterator = _with_head_snippet(iterator, head)
    if embeds is not None and embeds.tail:
        tail = (tail or b"") + embeds.tail
    body = _chain(iterator, tail) if tail else iterator
    response = StreamingResponse(_bounded(body), media_type="text/html; charset=utf-8")
    apply_content_headers(
        response,
        frame=frame,
        asset_origin=asset_origin_for(request),
        assets=assets_source_for(request),
        google_frames=bool(embeds and embeds.google_frames),
    )
    return response


def _embed_plan(
    request: Request,
    artifact: dict | None,
    *,
    mode: str = embed_support.TOP,
    parent_origin: str = "",
    inert: bool = False,
) -> embed_support.EmbedPlan:
    return embed_support.embed_plan(
        artifact, reader_origin=asset_origin_for(request), mode=mode, parent_origin=parent_origin, inert=inert
    )


# ---------------------------------------------------------------------------
# projections
# ---------------------------------------------------------------------------


def _visible_content_system(ref: str | None, ctx: ReaderContext) -> str | None:
    if not ref:
        return None
    if ref.startswith("agnes/") or ctx.actor is not None:
        return ref
    return None


def _meta_payload(ctx: ReaderContext) -> dict:
    from app.artifacts.access import role_name

    pub = ctx.artifact
    payload: dict[str, Any] = {
        "share_id": pub["share_id"],
        "title": pub["title"],
        "status": lifecycle.visible_status(pub["status"]),
        "visibility": pub["visibility"],
        "head_version": pub["head_version"],
        "head_mode": pub["head_mode"],
        "reader_menu": bool(pub["reader_menu"]),
        "comments_open": bool(pub.get("comments_open", True)),
        "comments_visible": bool(pub.get("comments_visible", True)),
        "form_responses": bool(pub.get("form_responses", False)),
        "design_system": pub.get("design_system_ref"),
        "content_system": _visible_content_system(pub.get("content_system_ref"), ctx),
        "writing_style": _visible_content_system(pub.get("writing_style_ref"), ctx),
        "protected": password_active(pub),
        "expires_at": _iso_expiry(pub.get("expires_at")) if lifecycle.status_enabled() else None,
        "presentation": pub.get("presentation") or "available",
        "updated_at": str(original_dates.effective_updated(pub) or ""),
        "your_level": ctx.level,
        "your_role": role_name(ctx.level) if ctx.actor is not None else None,
    }
    if space_reader_enabled():
        from src.repositories import artifact_spaces_repo

        space = artifact_spaces_repo().get(ctx.artifact_id)
        if space is not None:
            payload["space"] = {
                "home_mode": space["home_mode"],
                "index_layout": space["index_layout"],
                "revision": space["revision"],
                "effective_markdown_url": (
                    f"/p/{pub['share_id']}?representation=markdown" if space["home_mode"] == "index" else None
                ),
            }
    return payload


def _imported(row: dict, *extra: str) -> dict:
    stamp = row.get("imported_created_at")
    out = {
        "imported_author_name": row.get("imported_author_name"),
        "imported_created_at": _version_time(stamp) if stamp else None,
        "imported_original_id": row.get("imported_original_id"),
    }
    for key in extra:
        out[key] = row.get(key)
    return out


def _version_time(value: object) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value or "")


def _version_payload(
    row: dict,
    head_version: int | None,
    *,
    names: dict[str, str] | None = None,
    by_number: dict[int, dict] | None = None,
) -> dict:
    base_row = (by_number or {}).get(row.get("base_version")) if row.get("base_version") is not None else None
    return {
        "number": row["number"],
        "state": row["state"],
        "title": row["title"],
        "note": row.get("note"),
        "is_head": head_version is not None and row["number"] == head_version,
        "base_version": row.get("base_version"),
        "source_type": row.get("source_type"),
        "html_bytes": row.get("html_bytes"),
        "created_at": _version_time(row.get("finalized_at") or row.get("reserved_at")),
        "author": _author_label(row, names or {}) if row.get("author_user_id") else None,
        # Purely informational: does the version list need the "queries
        # changed" badge and its diff link?
        "queries_changed": bool(row.get("queries_hash"))
        and (base_row is None or base_row.get("queries_hash") != row.get("queries_hash")),
        **_imported(row),
    }


def _author_label(row: dict, names: dict[str, str]) -> str:
    """A display name for a thread/reply author.

    Never the raw ``author_user_id``: a share link is "anybody who has it",
    and the set of user ids on an instance is not something a link holder is
    entitled to enumerate. A row with no author was written by a guest
    before guest invitations were retired (migration ``0156``).
    """
    user_id = row.get("author_user_id")
    if user_id:
        return str(names.get(f"user:{user_id}") or "a reader")
    guest_id = row.get("author_guest_id")
    if guest_id:
        return str(names.get(f"guest:{guest_id}") or "a guest")
    return "former guest"


def _thread_payload(
    threads: list[dict],
    names: dict[str, str],
    viewer_id: str | None = None,
    artifact_id: str = "",
    resolutions: dict[str, dict] | None = None,
    imported_first: bool = False,
    viewer_guest_id: str | None = None,
    staleness: dict[str, dict] | None = None,
) -> list[dict]:
    """Threads as a link holder may see them: display names, never raw ids;
    ``mine`` says which ones the caller wrote and ``author_key`` is a
    per-artifact pseudonym that groups one person's comments."""
    from src.artifacts.secrets import comment_author_key

    def key_of(row: dict) -> str | None:
        guest_id = row.get("author_guest_id")
        return comment_author_key(artifact_id, row.get("author_user_id") or (f"guest:{guest_id}" if guest_id else None))

    def mine(row: dict) -> bool:
        if viewer_guest_id:
            return not row.get("author_user_id") and row.get("author_guest_id") == viewer_guest_id
        return bool(viewer_id) and row.get("author_user_id") == viewer_id

    out = []
    for thread in threads:
        extra: dict[str, Any] = {}
        if resolutions is not None and thread.get("selector"):
            extra = {
                "anchor": {"revision": thread["version_number"], **(thread.get("selector") or {})},
                "resolution": resolutions.get(str(thread["id"])),
            }
        if staleness is not None and thread.get("selector"):
            seen = staleness.get(str(thread["id"]))
            extra = {**extra, "anchor_stale": seen is not None and seen.get("state") != "found"}
        out.append(
            {
                **extra,
                "id": thread["id"],
                "kind": thread.get("kind") or ("passage" if thread.get("selector") else "document"),
                "origin": thread.get("origin") or "comment",
                "page_id": thread.get("page_id") or "home",
                "version_number": thread["version_number"],
                "selector": thread.get("selector") or {},
                "title": thread.get("title"),
                "body": thread.get("body") or "",
                "status": thread.get("status") or "open",
                "addressed_in_version": thread.get("addressed_in_version"),
                "status_note": thread.get("status_note"),
                "created_at": str(thread.get("created_at") or ""),
                "author_name": _author_label(thread, names),
                "author_key": key_of(thread),
                **_imported(thread, "imported_status_by_name"),
                "imported_first": imported_first,
                "mentions": [_mention_label(m, names) for m in thread.get("mentions") or []],
                "mine": mine(thread),
                "replies": [
                    {
                        "id": reply["id"],
                        "body": reply.get("body") or "",
                        "created_at": str(reply.get("created_at") or ""),
                        "author_name": _author_label(reply, names),
                        "author_key": key_of(reply),
                        **_imported(reply),
                        "imported_first": imported_first,
                        "mine": mine(reply),
                        "mentions": [_mention_label(m, names) for m in reply.get("mentions") or []],
                    }
                    for reply in thread.get("replies") or []
                ],
            }
        )
    return out


def _mention_label(mention: dict, names: dict[str, str]) -> dict:
    return {"name": names.get(f"user:{mention.get('user_id')}") or mention.get("name")}


def _author_names(artifact_id: str, threads: list[dict], *, signed_in: bool) -> dict[str, str]:
    """Resolve the user ids one comment or version list mentions."""
    user_ids = set()
    guest_ids = set()
    for thread in threads:
        for row in [thread, *(thread.get("replies") or [])]:
            if row.get("author_user_id"):
                user_ids.add(str(row["author_user_id"]))
            elif row.get("author_guest_id"):
                guest_ids.add(str(row["author_guest_id"]))
            user_ids.update(str(m["user_id"]) for m in row.get("mentions") or [] if m.get("user_id"))
    names: dict[str, str] = {}
    if guest_ids:
        from src.artifacts.guests import guest_labels

        names.update({f"guest:{guest_id}": label for guest_id, label in guest_labels(guest_ids).items()})
    if user_ids:
        from src.repositories import users_repo

        repo = users_repo()
        for user_id in user_ids:
            row = repo.get_by_id(user_id)
            if row:
                names[f"user:{user_id}"] = str(person_label(row, signed_in=signed_in, fallback="a reader"))
    return names


# ---------------------------------------------------------------------------
# liveness + discovery
# ---------------------------------------------------------------------------


@router.get("/health", dependencies=[Depends(_require_host_scope)])
def health() -> Response:
    response = JSONResponse({"status": "ok", "surface": "artifacts"})
    apply_chrome_headers(response)
    return response


@router.get("/llms.txt", dependencies=[Depends(_require_host_scope)])
def llms_txt() -> Response:
    """Plain-prose orientation for an agent handed a share link.

    Deliberately prose with absolute route shapes rather than a schema: the
    reader of this file is a model that has just been given one URL and needs
    to know what it is holding. The machine-readable twin is ``/context``.
    """
    from app.instance_config import get_public_url

    base = _host_origin()
    main = get_public_url().rstrip("/")
    pat_page = f"{main}{pages.PAT_PAGE_PATH}" if main else f"the main Agnes site's {pages.PAT_PAGE_PATH}"
    body = f"""# Artifacts on {_host() or "this host"}

This host serves Agnes artifacts: self-contained HTML or Markdown documents
published at a stable link, with versions and comments.

A share link looks like {base}/p/<share_id>. The share id in the URL is the
only credential an anonymous reader needs for a public artifact (a public
link may also carry a password). An artifact whose visibility is "instance"
needs an Agnes identity: open the link in a browser (you will be redirected
to sign in on the main origin and sent back) or send
`Authorization: Bearer <personal access token>`. The user creates that token
at {pat_page}; ask them for it, never for their password.

Without a usable identity or password, a document URL answers 401 in the form
you asked for: `Accept: application/json` gets a JSON error, an HTML client a
sign-in (or password) page, and anything else Markdown instructions for an AI
assistant. None of them says anything about the artifact beyond its share id.

Every served document also carries, right after <head>, an HTML comment "For
AI assistants", <link rel="describedby" href="/context">, a Markdown
<link rel="alternate"> and <meta name="agnes:artifact" content="share_id=…;
version=…">.

Routes, all relative to {base}/p/<share_id>:

  (root)                 the head version, as HTML
  /raw                   the same bytes with nothing appended; ?download=1 for a file
  /source                the retained Markdown or HTML source
  /meta                  JSON metadata (readable even while password-locked)
  /live                  JSON change pointer, for polling
  /v/<n>                 one specific version
  /versions              JSON version list; ?format=html for a page
  /diff/<a>..<b>         diff between two versions; ?format=unified|json|html|visual
  /comments              JSON comment threads you may see; POST to add one
  /review                the review page: select text to comment on a passage
  /export/markdown       the document as Markdown
  /unlock                POST a password for a protected artifact

Host-level routes: {base}/context (machine-readable manifest), {base}/ds
(design-system gallery), {base}/health.

The full know-how: {base}/skill is ONE Markdown skill (SKILL.md format)
covering publishing, sharing, versions, live data and comments — load it
into your own agent runtime. {base}/agent is a ready-made Claude Code
subagent ("artifacts-assistant") that uses it. Both are generated from the
built-in `artifact-publisher` plugin in the Agnes Library, so they match what
a Claude Code user already has installed.

You can also reach this artifact through the main Agnes origin's API
(`/api/artifacts/...`, bearer-token authenticated), the `agnes artifact ...`
CLI, or the `artifact_*` MCP tools (an agent with an MCP session already has
them) — see {base}/context for the full surface.

A password-protected artifact takes its password in the
X-Artifact-Password header; never put it in a URL.

Roles. Reader — reads. Commenter — reads and comments. Editor — publishes new
versions and changes settings (the owner and admins are Editors). Whoever
can open an artifact may also comment while its owner leaves "anyone who can
open it may comment" on.

Comments — the one way to contribute. Only Editors publish versions; everyone
else contributes a comment, of one of two kinds:

  - a passage comment anchors to a quote (the review page, or POST /comments
    with {{"version": <n>, "selector": {{"exact": "...", "prefix": "", "suffix": ""}}, "body": "..."}});
  - a document comment is Markdown up to 200 KB about the whole version — what
    an assistant sends, e.g. its complete suggested text:
    POST /comments with {{"body": "<markdown>", "title": "<optional>", "version": <n>}}
    (version defaults to the head).

If you were handed this link to review it:

  1. read the document as Markdown: GET /export/markdown (and /meta for the
     head version number);
  2. discuss it with your human — the comment is theirs, you draft it;
  3. post ONE document comment (it may contain the complete rewritten text);
  4. GET /comments shows it with its status: open, addressed (in vN — the
     version that incorporated it) or dismissed.

Commenting needs a signed-in reader (`Authorization: Bearer <personal
access token>`), and is refused once commenting is closed or the artifact is in the trash.

The owner's assistant is notified by a `comment` webhook, lists the open
comments (GET /api/artifacts/<id>/comments?status=open on the main origin),
publishes the next version, then marks each one addressed in it
(PATCH /api/artifacts/<id>/comments/<thread_id>
{{"status": "addressed", "addressed_in_version": <n>}}). The `agnes artifact
comment` / `comments` / `comment-status` CLI and the `artifact_comment*` MCP
tools do the same and accept this link wherever they take an artifact id.
The built-in `artifact-collaboration` skill walks both sides.

Live data: an artifact may carry named catalog queries. Only a signed-in
reader's document gets a data token for them; an anonymous reader sees the
stored snapshot (or, where the author allowed it, a public one).

Before publishing a version (Editors): read /meta and /versions, send the
`base_version` you worked from (a base that is no longer the latest version
is refused with 409 base_not_head: re-read, re-apply, publish), always send `markdown_source` alongside HTML,
always send a one-to-two sentence `summary` and a few `keywords` (they are
what the artifacts list shows and searches).
{_final_instruction()}"""
    if embed_support.embeds_enabled():
        body += (
            "\nEmbeds: in an HTML page, mark a link with the bare attribute data-agnes-embed, "
            '<a href="PROVIDER URL" data-agnes-embed>Title</a>; in a Markdown page write {embed} right after '
            "the link, [Title](PROVIDER URL){embed}. Never write an iframe. YouTube, Vimeo, Loom "
            "and Figma links become a card that plays outside the page; Google Sheets and Docs links "
            "(/spreadsheets/d/ID, /document/d/ID) show inline only on a static page, that is one without "
            "live data and without form responses, and are a plain link otherwise. Anything else stays a link.\n"
        )
    response = PlainTextResponse(body)
    apply_chrome_headers(response)
    return response


@router.get("/skill", dependencies=[Depends(_require_host_scope)])
def skill() -> Response:
    """The artifacts know-how as ONE ``SKILL.md``, for any agent runtime.

    Generated from the built-in ``artifact-publisher`` plugin's skills (see
    :mod:`app.artifacts.know_how`), so it is the same guidance a Claude Code
    user installs from the Library. Public like ``/llms.txt``: it describes
    the feature, never an artifact.
    """
    from app.artifacts import know_how

    response = Response(know_how.consolidated_skill(), media_type=know_how.MEDIA_TYPE)
    apply_chrome_headers(response)
    return response


@router.get("/agent", dependencies=[Depends(_require_host_scope)])
def agent() -> Response:
    """The ``artifacts-assistant`` subagent definition (Claude Code format)."""
    from app.artifacts import know_how

    response = Response(know_how.agent_definition(), media_type=know_how.MEDIA_TYPE)
    apply_chrome_headers(response)
    return response


@router.get("/context", dependencies=[Depends(_require_host_scope)])
def context(request: Request) -> Response:
    """The machine-readable manifest: routes, auth and the LIVE limits.

    The limits are read at request time, not baked in, because an operator can
    change them in ``/admin/server-config`` — a manifest that advertised the
    defaults would be a document about a different instance.
    """
    from app.instance_config import artifacts_config, artifacts_limits

    limits = artifacts_limits()
    config = artifacts_config()
    from app.instance_config import get_public_url

    base = _host_origin()
    main = get_public_url().rstrip("/")
    payload = {
        "service": "agnes-artifacts",
        "host": _host(),
        "base_url": base,
        "llms_txt": "/llms.txt",
        # The know-how (the built-in artifact-publisher plugin): one SKILL.md
        # for any agent runtime, and the Claude Code subagent definition.
        "skill": "/skill",
        "agent": "/agent",
        "external_access": config.get("external_access"),
        "authentication": {
            "anonymous": "public artifacts only",
            "viewer_cookie": cookie_name(request, VIEWER_COOKIE),
            "bearer": "Authorization: Bearer <personal access token>",
            "personal_access_token_page": f"{main}{pages.PAT_PAGE_PATH}" if main else pages.PAT_PAGE_PATH,
            "password_header": "X-Artifact-Password",
            "unauthenticated_response": {
                "description": (
                    "A document route a caller may not read yet (instance-only without an "
                    "identity, or password-locked) answers 401 by content negotiation. None of "
                    "the answers reveals anything about the artifact beyond its share id."
                ),
                "application/json": "JSON error (authentication_required / password_required)",
                "text/html": (
                    "a sign-in (or password) gate page with a 'For AI assistants' section; in a browser "
                    "its script continues into sign-in"
                ),
                "default": "text/markdown instructions for an AI assistant",
            },
        },
        "document_hints": (
            "Every served document carries, right after <head>, an HTML comment 'For AI assistants', "
            '<link rel="describedby" href="/context">, <link rel="alternate" type="text/markdown" '
            'href="/p/{share_id}/export/markdown">, <link rel="help" href="/llms.txt"> and '
            '<meta name="agnes:artifact" content="share_id=...; version=...">. /raw stays byte-exact.'
        ),
        "limits": {
            key: limits[key]
            for key in (
                "max_html_bytes",
                "max_versions_per_day",
                "max_comments_per_hour",
                "max_live_versions",
                "max_concurrent_streams",
                "max_exports_per_hour",
                "diff_max_bytes",
            )
        },
        "routes": _route_catalogue(),
        "design_system_gallery": {
            "path": "/ds",
            "json": "/ds?format=json",
            "page_size": 200,
            "order": "updated_at DESC, id ASC",
            "pagination": "Pass next_cursor as cursor; null means the last page. HTML offers a Next page link.",
            "invalid_cursor": "400 invalid_cursor; cursor is bounded to 512 characters.",
            "consistency": (
                "An edit moves a row to the top and can omit an unseen row during a walk. "
                "For exact enumeration use the authenticated /api/design-systems?order=id&after= cursor."
            ),
        },
        "live_data": {
            "description": (
                "An artifact may carry named, author-published catalog queries. A signed-in "
                "reader's document is served with a short-lived data token and a helper script "
                "that reads them; nothing else on the page can reach the instance."
            ),
            "routes": [
                "/p/{share_id}/data",
                "/p/{share_id}/data/{name}",
                "/p/{share_id}/data/refresh",
                "/p/{share_id}/data/refresh/{run_id}",
                "/p/{share_id}/data/auto-refresh",
                "/p/{share_id}/data/jobs/{job_id}",
                "/p/{share_id}/data/token",
            ],
            "helper": "/_static/agnes-artifact.js",
            "helper_api": [
                "Agnes.data(name)",
                "Agnes.refresh()",
                "Agnes.freshness()",
                "Agnes.onData(fn)",
                "Agnes.live(seconds)",
            ],
            "modes": ["none", "shared", "viewer"],
            "authentication": "Authorization: Bearer <data token from the document's helper tag>",
            "sign_in_rule": (
                "Live data needs an Agnes identity: an anonymous link holder is "
                "answered 403 sign_in_required and the document shows whatever snapshot it has -- "
                "unless the author published a public snapshot (public_snapshot_allowed on a shared, "
                "public, passwordless artifact), which the two read routes serve without a token."
            ),
            "skill": "artifact-live-data",
        },
        "help": [{"href": route, "title": title} for route, title in pages.HELP_DOCUMENTS],
        "roles": {
            "description": (
                "Sharing levels, Google-Docs style. The stored values are read / contribute / manage; "
                "the role names are accepted as aliases (case-insensitive) wherever a level is given."
            ),
            "reader": {"level": "read", "may": "read"},
            "commenter": {"level": "contribute", "may": "read and comment"},
            "editor": {
                "level": "manage",
                "may": "publish new versions, change settings, moderate comments",
            },
            "owner_and_admins": "full Editors",
        },
        "comments": {
            "description": (
                "The one way to contribute to an artifact you do not edit. Two kinds, one thread "
                "object: a PASSAGE comment anchors to a quote (the review page); a DOCUMENT comment "
                "is Markdown up to 200 KB about one version -- what an assistant sends, e.g. its "
                "complete suggested text. Only Editors publish versions; an Editor folds comments "
                "into the next version and marks them addressed in it."
            ),
            "reviewer_steps": [
                "GET /p/{share_id}/export/markdown -- read the document as Markdown",
                "discuss it with your human; the comment is theirs, you draft it",
                "POST /p/{share_id}/comments {body, title?, version?} -- ONE document comment",
                "GET /p/{share_id}/comments -- your comment and whether it was addressed (in vN) or dismissed",
            ],
            "owner_steps": [
                "GET /api/artifacts/{id}/comments?status=open -- the open comments, both kinds",
                "POST /api/artifacts/{id}/versions -- publish the version that incorporates them",
                (
                    "PATCH /api/artifacts/{id}/comments/{thread_id} "
                    '{"status": "addressed", "addressed_in_version": n} -- or "dismissed" with a note'
                ),
            ],
            "endpoints": [
                "GET /p/{share_id}/comments",
                "POST /p/{share_id}/comments",
                "POST /p/{share_id}/comments/{thread_id}/replies",
                "POST /p/{share_id}/comments/{thread_id}/status",
            ],
            "authentication": "Authorization: Bearer <personal access token> (a signed-in reader)",
            "who_may_comment": (
                "Commenters and Editors always; everyone who can open the artifact while its "
                "'anyone who can open it may comment' setting (comments_open) is on; never an "
                "anonymous caller; refused once the artifact is trashed"
            ),
            "visibility": (
                "everyone who can open the artifact sees every thread while comments_visible is on; "
                "otherwise Editors see all and everyone else only their own"
            ),
            "limits": {
                "passage_body_chars": 10_000,
                "document_body_bytes": 200 * 1024,
                "max_title_chars": 200,
                "rate": "max_comments_per_hour",
            },
            "statuses": ["open", "addressed", "dismissed"],
            "who_sets_status": (
                "Editors (addressed in vN / dismissed / reopen); the author may withdraw their own open "
                "comment (dismissed)"
            ),
            "webhook_event": "comment",
            "link_resolution": (
                "GET /api/artifacts/by-share/{share_id} (main origin) returns the artifact id for a reader "
                "link; the CLI and MCP tools accept the link itself wherever they take an artifact id"
            ),
            "skill": "artifact-collaboration",
        },
        "contribute": {
            "description": (
                "The full surface an assistant needs to read or comment on an artifact, beyond the reader routes above."
            ),
            "main_origin_api": {
                "base_url": "/api/artifacts",
                "authentication": "Authorization: Bearer <personal access token>",
                "endpoints": [
                    "GET /api/artifacts",
                    "GET /api/artifacts/{id}",
                    "GET /api/artifacts/{id}/versions",
                    "POST /api/artifacts/{id}/versions (Editors: publish a version)",
                    "PATCH /api/artifacts/{id}/versions/{n}/summary (edit a version's summary and keywords)",
                    "GET /api/artifacts/{id}/comments?status=&kind=",
                    "POST /api/artifacts/{id}/comments (a passage comment with selector, else a document comment)",
                    "GET /api/artifacts/{id}/comments/{thread_id}",
                    "POST /api/artifacts/{id}/comments/{thread_id}/replies",
                    "PATCH /api/artifacts/{id}/comments/{thread_id} (Editors: addressed / dismissed / open)",
                    "GET /api/artifacts/by-share/{share_id} (reader link -> artifact id)",
                    "GET /api/design-systems",
                ],
            },
            "mcp_tools": [
                "artifact_create",
                "artifact_update",
                "artifact_get",
                "artifact_list",
                "artifact_versions",
                "artifact_diff",
                "artifact_comments",
                "artifact_comment",
                "artifact_comment_get",
                "artifact_comment_reply",
                "artifact_comment_status",
                "artifact_share",
                "artifact_set_summary",
                "artifact_suggest_summary",
                "artifact_code_review",
            ],
            "cli": "agnes artifact ... (every command takes an artifact id, a share id or the reader link)",
            "skill": "artifact-publisher",
            "skills": [
                "artifact-publisher",
                "artifact-collaboration",
                "artifact-live-data",
                "artifact-content-systems",
            ],
            "operating_rules": [
                "read /meta, /versions and /comments (or the equivalent MCP tools) before writing anything",
                "reviewing someone else's artifact? post ONE document comment, never a version",
                "Editors: always send `markdown_source` alongside HTML content",
                (
                    "Editors: always send a one-to-two sentence `summary` and a few `keywords` when "
                    "publishing a version -- they are what the artifacts list shows and searches"
                ),
                (
                    "Editors: always send the `base_version` you worked from; a base that is no longer "
                    "the latest version is refused with 409 base_not_head"
                ),
                "stop once the author closes commenting or says the review is over",
            ],
        },
    }
    response = JSONResponse(payload)
    apply_chrome_headers(response)
    return response


def _route_catalogue() -> list[dict]:
    """Every reader route, as a machine can see it.

    Built from the registered routes rather than hand-listed, so ``/context``
    cannot describe a surface that no longer exists (or omit a new one).
    """
    out = []
    for route in router.routes:
        if not isinstance(route, APIRoute):
            continue
        path = route.path[len(INTERNAL_PREFIX) :] or "/"
        if path.startswith("/_") or path == app_links.ASSOCIATION_PATH:
            continue  # internal plumbing: /_handoff, /_static
        out.append(
            {
                "path": path,
                "methods": sorted(route.methods or set()),
                "content": bool(getattr(route, "artifact_content", False)),
            }
        )
    return sorted(out, key=lambda row: row["path"])


# ---------------------------------------------------------------------------
# static assets
# ---------------------------------------------------------------------------


@router.get("/_static/{name}", dependencies=[Depends(_require_host_scope)])
def static_asset(name: str, request: Request) -> Response:
    """Serve one of the allowlisted assets. Anything else is ``404``.

    ``name`` never reaches the filesystem: it is a dictionary key, and the
    path that does reach ``FileResponse`` is the constant stored beside it.
    Path traversal is therefore not defended against here — it is not
    expressible.
    """
    entry = _STATIC_FILES.get(name)
    if entry is None:
        raise HTTPException(status_code=404, detail={"error": "not_found"})
    relative, media_type = entry
    path = _STATIC_ROOT / relative
    if not path.is_file():
        raise HTTPException(status_code=404, detail={"error": "not_found"})
    response = FileResponse(path, media_type=media_type, stat_result=path.stat())
    apply_static_headers(response)
    if not relative.startswith(_VENDORED_STATIC_PREFIX):
        response.headers["cache-control"] = "no-cache"
        etag = response.headers.get("etag")
        if etag and etag in request.headers.get("if-none-match", ""):
            not_modified = Response(status_code=304)
            for header in ("etag", "cache-control", "x-content-type-options", "referrer-policy", "x-robots-tag"):
                not_modified.headers[header] = response.headers[header]
            return not_modified
    return response


@router.get("/_static/fonts/{path:path}", dependencies=[Depends(_require_host_scope)])
def static_font_asset(path: str) -> Response:
    """Serve the bundled design-system font stylesheet and its woff2 files.

    Two shapes are allowed: exactly ``fonts.css``, and ``family/file.woff2``
    matching :data:`_FONT_WOFF2_RE`. Either way the candidate path is
    resolved and checked against the real (symlink-free) fonts directory
    before it is served -- pattern-matching the *name* is not by itself a
    containment proof.

    ``Access-Control-Allow-Origin: *`` is set on the woff2 files (and is
    harmless on the stylesheet): the document that references them is
    ``sandbox``ed without ``allow-same-origin``, so its origin is opaque
    (``null``) and a font fetch from it is a cross-origin request no
    same-origin response header can satisfy.
    """
    if path == "fonts.css":
        from app.switches import switch_value

        candidate = _FONTS_ROOT / ("fonts.css" if switch_value("artifact_web_editor") else "fonts-base.css")
        media_type = "text/css; charset=utf-8"
    elif _FONT_WOFF2_RE.match(path):
        candidate = _FONTS_ROOT / path
        media_type = "font/woff2"
    else:
        raise HTTPException(status_code=404, detail={"error": "not_found"})
    try:
        resolved = candidate.resolve(strict=True)
        fonts_root = _FONTS_ROOT.resolve(strict=True)
    except OSError:
        raise HTTPException(status_code=404, detail={"error": "not_found"}) from None
    if fonts_root != resolved and fonts_root not in resolved.parents:
        raise HTTPException(status_code=404, detail={"error": "not_found"})
    if not resolved.is_file():
        raise HTTPException(status_code=404, detail={"error": "not_found"})
    response = FileResponse(resolved, media_type=media_type)
    apply_static_headers(response)
    if path == "fonts.css":
        response.headers["cache-control"] = "public, max-age=300"
    response.headers["access-control-allow-origin"] = "*"
    return response


@router.get("/favicon.ico", dependencies=[Depends(_require_host_scope)])
def favicon() -> Response:
    from app.instance_config import get_instance_favicon

    href = get_instance_favicon()
    if href.startswith(("https://", "http://")):
        return RedirectResponse(href, status_code=302)
    path = pages.favicon_file(href) or (_STATIC_ROOT / pages.DEFAULT_FAVICON)
    if not path.is_file():
        raise HTTPException(status_code=404, detail={"error": "not_found"})
    media_type = mimetypes.guess_type(path.name)[0] or "image/x-icon"
    response = FileResponse(path, media_type=media_type)
    apply_static_headers(response)
    response.headers["cache-control"] = "public, max-age=300"
    return response


@router.get(app_links.ASSOCIATION_PATH, dependencies=[Depends(_require_host_scope)])
def apple_app_site_association() -> Response:
    payload = app_links.association()
    if payload is None:
        raise HTTPException(status_code=404, detail={"error": "not_found"})
    response = JSONResponse(payload)
    apply_chrome_headers(response)
    response.headers["cache-control"] = app_links.CACHE_CONTROL
    return response


# ---------------------------------------------------------------------------
# the one-time handoff (spec §8.2, step 3)
# ---------------------------------------------------------------------------


@router.get("/_handoff", dependencies=[Depends(_require_host_scope)])
def redeem_handoff(request: Request, c: str = "") -> Response:
    """Redeem a one-time code minted by the main origin and mint the cookie.

    Four checks, all of which must hold:

    1. the code exists — and is consumed by ``kv_delete``, a get-and-delete,
       so a replay finds nothing (a race between two redemptions gives
       exactly one of them the value);
    2. ``sha256(pub_hs cookie)`` equals the ``nonce_hash`` the main origin
       stored, so a code lifted from a log or a ``Referer`` is useless without
       the browser that started the flow;
    3. the stored ``host`` is this host, so a code minted for one instance's
       reader host cannot be spent on another's;
    4. the share id still resolves;
    5. the credential the code was minted under is still live
       (:func:`app.artifacts.reader_auth.code_binding_user`): the account is
       usable, that main-origin credential was not revoked or expired, and no
       view-as change happened since the code was minted.

    The viewer cookie inherits the code's issue time and originating
    credential, and never outlives that credential: exchanging a code does
    not make a session younger than what it was checked against.

    Nothing about the code or the nonce is logged, on any branch.
    """
    from app.coordination.factory import coordination

    failure = JSONResponse({"error": "handoff_invalid"}, status_code=400)
    apply_chrome_headers(failure)

    if not c:
        return failure
    raw = coordination().kv_delete(handoff_key(c))
    if not raw:
        return failure
    try:
        ticket = json.loads(raw)
    except (TypeError, ValueError):
        return failure

    nonce = request.cookies.get(cookie_name(request, HANDOFF_NONCE_COOKIE)) or ""
    if not nonce or nonce_hash(nonce) != ticket.get("nonce_hash"):
        return failure
    if str(ticket.get("host") or "") != _host():
        return failure

    share_id = str(ticket.get("share_id") or "")
    user_id = str(ticket.get("user_id") or "")
    if not share_id or not user_id:
        return failure

    from app.artifacts.reader_auth import code_binding_user

    binding = ticket.get("binding")
    if code_binding_user(binding, user_id) is None:
        return failure
    origin = binding["origin"]

    # A handoff minted during admin view-as yields a READ-ONLY session that
    # expires with the view-as ticket (see `app/web/router.py`).
    import time as _time

    ttl_s = DEFAULT_COOKIE_TTL_SECONDS
    view_as = ticket.get("view_as")
    if view_as:
        try:
            ttl_s = min(ttl_s, int(view_as.get("expires_at") or 0) - int(_time.time()))
        except (AttributeError, TypeError, ValueError):
            return failure
        if ttl_s <= 0:
            return failure
        # The admin behind the view-as is whose revocation and view-as epoch
        # govern it — the binding must say the same.
        if str(binding.get("admin") or "") != str(view_as.get("viewer_user_id") or ""):
            return failure
    elif str(binding.get("admin") or "") != user_id:
        return failure
    try:
        origin_exp = int(origin.get("exp") or 0)
    except (TypeError, ValueError):
        return failure
    if origin_exp:
        ttl_s = min(ttl_s, origin_exp - int(_time.time()))
        if ttl_s <= 0:
            return failure

    # Back to the page the reader opened, when it is still inside THIS
    # artifact (the cookie is host-writable, so it is checked against the
    # share id the redeemed code names, never taken on trust).
    return_cookie = request.cookies.get(cookie_name(request, HANDOFF_RETURN_COOKIE)) or ""
    target = decode_return_cookie(return_cookie, share_id) or f"/p/{share_id}"
    target = _with_passage(request, target, share_id)
    anchor = viewer_links.anchor_for(
        request.cookies.get(cookie_name(request, viewer_links.ANCHOR_COOKIE)) or "", share_id
    )
    if anchor and "#" not in target:
        target += f"#{anchor}"
    response = RedirectResponse(target, status_code=302)
    delete_reader_cookie(response, request, viewer_links.ANCHOR_COOKIE)
    set_reader_cookie(
        response,
        request,
        viewer_links.MEMBER_COOKIE,
        "1",
        max_age=viewer_links.MEMBER_COOKIE_MAX_AGE,
        httponly=True,
        samesite="lax",
    )
    set_reader_cookie(
        response,
        request,
        VIEWER_COOKIE,
        mint_viewer_cookie(
            user_id,
            _host(),
            ttl_s,
            view_as=bool(view_as),
            viewer_user_id=str(view_as.get("viewer_user_id") or "") if view_as else None,
            issued_ms=int(binding["issued_ms"]),
            origin=origin,
        ),
        max_age=ttl_s,
        httponly=True,
        samesite="lax",
    )
    delete_reader_cookie(response, request, HANDOFF_NONCE_COOKIE)
    delete_reader_cookie(response, request, HANDOFF_RETURN_COOKIE)
    _spend_passage(response, request)
    apply_chrome_headers(response)
    log_safe(
        user_id=user_id,
        action="artifact.viewer_session",
        resource=f"artifact:{share_id}",
        params={"host": _host(), "view_as": bool(view_as)},
    )
    return response


# ---------------------------------------------------------------------------
# sign-out (the reader host's own session only)
# ---------------------------------------------------------------------------

#: Where a sign-out may return to: a document on this host, nothing else.
_SIGN_OUT_NEXT_RE = re.compile(r"^/p/[A-Za-z0-9_-]{1,64}(/review)?$")


def _sign_out_next(value: str) -> str:
    return value if _SIGN_OUT_NEXT_RE.fullmatch(value or "") else ""


def _signed_in_here(request: Request) -> bool:
    from src.artifacts.secrets import read_viewer_claims

    return read_viewer_claims(request.cookies.get(cookie_name(request, VIEWER_COOKIE)) or "", _host()) is not None


@router.get("/_signout", dependencies=[Depends(_require_host_scope)])
def sign_out_confirm(request: Request, next: str = "") -> Response:
    """Confirm signing this browser out of the reader host.

    A page with a POST form rather than a GET that signs out: the reader host
    never changes state on a GET (security playbook), and a link in an
    author's document could otherwise sign a reader out on sight. The menu's
    "Sign out of the reader host" row links here.
    """
    token = mint_csrf(request)
    response = HTMLResponse(
        pages.sign_out_page(csrf_token=token, next_path=_sign_out_next(next), signed_in=_signed_in_here(request))
    )
    set_csrf_cookie(response, request, token)
    apply_chrome_headers(response)
    response.headers["content-security-policy"] = GATE_CSP
    _allow_own_form_origin(response)
    return response


@router.post("/_signout", dependencies=[Depends(_require_host_scope)])
def sign_out(request: Request, csrf_token: str = Form(""), next: str = Form("")) -> Response:
    """End this browser's reader-host session (``pub_session``).

    Only this host's session: the main origin's session is not reachable
    from here, by design. The session is ended server-side
    (:func:`app.artifacts.reader_auth.end_reader_session`), not only
    forgotten by this browser, so the same cookie replayed — and every data
    token a document holds under it — stops working too.

    Useful in production (a shared computer, switching accounts) and the
    way to read a public link as an anonymous visitor on a
    local ``LOCAL_DEV_MODE`` stack, where the main origin signs every
    browser in as the dev admin and any earlier handoff left that session
    here. CSRF-gated like the unlock form; ``Origin: null`` refused like
    every reader-host write.
    """
    from app.artifacts.reader_auth import origin_allowed
    from src.artifacts.secrets import read_viewer_claims

    if not origin_allowed(request):
        return reader_error_response(request, 403, "This sign-out did not come from this site.")
    if not csrf_ok(request, csrf_token):
        return reader_error_response(request, 403, "This sign-out form expired. Open it again.")
    session = read_viewer_claims(request.cookies.get(cookie_name(request, VIEWER_COOKIE)) or "", _host())
    if session is not None:
        from app.artifacts.reader_auth import end_reader_session

        end_reader_session(session.reader_session_id, session.expires_s)
    response = HTMLResponse(
        pages.sign_out_page(csrf_token="", next_path=_sign_out_next(next), signed_in=False, done=True)
    )
    delete_reader_cookie(response, request, VIEWER_COOKIE)
    delete_reader_cookie(response, request, HANDOFF_NONCE_COOKIE)
    apply_chrome_headers(response)
    response.headers["content-security-policy"] = GATE_CSP
    if session is not None:
        log_safe(
            user_id=session.user_id,
            action="artifact.viewer_session.end",
            resource=f"host:{_host()}",
            params={"host": _host(), "view_as": session.view_as},
        )
    return response


# ---------------------------------------------------------------------------
# the documents
# ---------------------------------------------------------------------------


def _agent_may_read(ctx: ReaderContext) -> bool:
    from app.artifacts.access import agent_read_level, at_least

    if ctx.user is None:
        return False
    return at_least(agent_read_level(ctx.user, ctx.artifact, str(ctx.artifact.get("share_id") or "")), "read")


def _reader_may_chat(ctx: ReaderContext, request: Request) -> bool:
    from app.api.chat import user_may_start_chat

    return user_may_start_chat(request.app, ctx.user)


def _measured_by_name(ctx: ReaderContext) -> bool:
    if ctx.guest is not None:
        return True
    return (
        ctx.actor is not None
        and not ctx.read_only
        and isinstance(ctx.binding, dict)
        and ctx.binding.get("sb") in ("cookie", "code")
    )


def _menu_tail(
    ctx: ReaderContext,
    request: Request,
    number: int | None = None,
    *,
    head: bool = False,
    space_parent: dict | None = None,
    space_home: bool = False,
    copy_path: str | None = None,
    presentation: str | None = None,
    page: dict | None = None,
) -> bytes | None:
    """The reader-menu tag, when this artifact has the menu on.

    Appended to the RESPONSE, after the last byte. Browsers execute a trailing
    script regardless of where ``</body>`` sits, and appending rather than
    splicing means the stored object is never parsed, never rewritten, and
    ``/raw`` stays byte-exact.

    With the menu off, reads are still recorded when readership is on, so the
    menu's "Reads are recorded" disclosure is appended on its own instead --
    the owner may hide the menu, not the fact that reads are tracked.

    ``number`` is the version being shown (``None`` for the head route),
    forwarded as ``version`` — the status block always names a version, and
    reading it off ``ctx`` alone would show the head version even on a
    numbered ``/v/{n}`` route.
    """
    from app.artifacts.knowledge import enabled as knowledge_enabled
    from app.instance_config import artifact_chat_enabled, get_instance_brand_short

    pub = ctx.artifact
    if not pub.get("reader_menu"):
        if pub.get("readership_enabled"):
            tag = pages.read_notice_script_tag(named=_measured_by_name(ctx))
            return ("\n" + tag).encode("utf-8")
        return None
    discuss_url = ask_url = None
    # Offered only where the chat it opens can actually read the artifact —
    # the same ``agent_read_level`` the discuss context and the agent read
    # routes resolve through (a password-protected public link without a
    # grant would otherwise show a dead link).
    #
    # ...and only to a reader who could start that chat at all (chat on for
    # the instance, the `chat` grant through the same check the chat API
    # gates on) — otherwise the link lands on a no-access page.
    if (
        page is None
        and ctx.actor is not None
        and not ctx.read_only
        and _agent_may_read(ctx)
        and _reader_may_chat(ctx, request)
    ):
        origin = main_origin()
        if origin:
            # The share id, never the internal id: only the share id opens a
            # public link (``agent_read_level``), so a "Rotate link" cuts the
            # chat off together with the link.
            discuss_url = f"{origin}/chat?artifact={quote(str(pub['share_id']), safe='')}"
            # "Ask Agnes" (spec §5.7): the companion page, under the same
            # guard plus the two chat gates — the instance switch (read per
            # call) and the artifact's own opt-in — so the menu never offers
            # a page that would answer `artifact_chat_disabled`. Same-tab,
            # same share-id addressing as Discuss.
            if pub.get("chat_enabled") and artifact_chat_enabled():
                asked_version = number if number is not None and number != pub.get("head_version") else None
                ask_url = origin + pages.ask_page_path(str(pub["share_id"]), asked_version)
    # The per-artifact deny-list (spec §8.5 v2): read tolerantly -- an
    # unknown key (a row retired since the row was saved, or a stray value
    # from direct DB access) is simply never matched by the menu script, not
    # a reason to fail the whole document response.
    from src.artifacts.reader_menu import READER_MENU_ITEMS

    stored_hidden = pub.get("reader_menu_hidden") or []
    hidden = [key for key in stored_hidden if isinstance(key, str) and key in READER_MENU_ITEMS]
    # "Manage document": offered only to a caller who may actually manage
    # this artifact right now -- the same ``at_least(..., "manage")`` rule
    # the status bar's own "may_finalize" resolves through -- and never for
    # a view-as (read-only) session, same as Discuss/Ask above.
    manage_url: str | None = None
    sharing_url: str | None = None
    edit_url: str | None = None
    edit_label: str | None = None
    if ctx.actor is not None and not ctx.read_only:
        from app.artifacts.access import at_least

        if at_least(ctx.level, "manage"):
            origin = main_origin()
            if origin:
                manage_url = origin + "/artifacts/" + quote(str(pub["id"]), safe="")
                from app.artifacts.edit_entry import edit_entry

                entry = None
                if page is None:
                    entry = edit_entry(request.app, ctx.user, pub, ctx.level)
                elif number is not None and page.get("head_version") == number:
                    entry = edit_entry(request.app, ctx.user, pub, ctx.level, page)
                if entry is not None and entry.state == "edit":
                    if entry.route == "sheet":
                        from app.artifacts.edit_entry import sheet_editor_path

                        edit_url = origin + sheet_editor_path(str(pub["id"]))
                    elif entry.route == "agnes" and entry.agnes_url:
                        edit_url = origin + entry.agnes_url
                    elif page is None:
                        edit_url = manage_url + "?edit=1"
                    else:
                        edit_url = manage_url + "?" + urlencode({"edit": "1", "page": str(page["id"])})
                    edit_label = f"Edit with {get_instance_brand_short()}" if entry.route == "agnes" else "Edit"
    context_query = pages.space_context_query(space_parent) if space_parent else {}
    nearby_url = _nearby_url(ctx, page, context_query) if "nearby" not in hidden else None
    from app.artifacts import similar

    similar_token = (
        similar.token_for(ctx, page, number if number is not None else pub.get("head_version"))
        if "nearby" not in hidden and not space_home
        else None
    )
    if manage_url:
        manage_query = {**context_query, **({"page": str(page["id"])} if page is not None else {})}
        if number is not None and not head:
            manage_query["page_version" if page is not None else "version"] = str(int(number))
        if manage_query:
            manage_url += "?" + urlencode(manage_query)
        if at_least(ctx.level, "owner"):
            sharing_url = manage_url + "#pd-share"
        manage_url += "#pd-sheet"
    if copy_path is None:
        copy_path = "/p/" + quote(str(pub["share_id"]), safe="")
        query = {"latest": "1"} if page is None else {}
        if space_parent is not None:
            query.update(pages.space_context_query(space_parent))
        if query:
            copy_path += "?" + urlencode(query)
    from app.switches import switch_value

    open_comments = (
        _open_comment_count(ctx)
        if page is None and "comment" not in hidden and switch_value("artifact_comment_flow")
        else None
    )
    tag = pages.reader_menu_script_tag(
        str(pub["share_id"]),
        readership_enabled=bool(pub.get("readership_enabled")),
        signed_in=ctx.actor is not None,
        named=_measured_by_name(ctx),
        view_as=ctx.read_only,
        may_comment=_may_comment_now(ctx) and (page is None or _page_comments_enabled()),
        selection_comment=knowledge_enabled()
        and (page is not None or number is None or number == pub.get("head_version")),
        presentation=presentation if presentation is not None else str(pub.get("presentation") or "available"),
        status=lifecycle.visible_status(str(pub.get("status") or "draft")),
        expires_at=_iso_expiry(pub.get("expires_at")) if lifecycle.status_enabled() else None,
        discuss_url=discuss_url,
        ask_url=ask_url,
        version=number if number is not None else pub.get("head_version"),
        hidden=hidden,
        manage_url=manage_url,
        sharing_url=sharing_url,
        nearby_url=nearby_url,
        edit_url=edit_url,
        edit_label=edit_label,
        brand=get_instance_brand_short(),
        numbers=_has_verifiable_numbers(ctx) if page is None else False,
        space_parent=space_parent,
        space_home=space_home,
        copy_path=copy_path,
        share_url=(
            _share_url(pub)
            if page is None
            and copy_path in {"/p/" + quote(str(pub["share_id"]), safe="") + tail for tail in ("", "?latest=1")}
            else None
        ),
        open_comments=open_comments,
        xlsx=page is None and _serves_sheet(ctx, number if number is not None else pub.get("head_version")),
        similar_token=similar_token,
        page_id=str(page["id"]) if page is not None else None,
        pages_url=(
            "/p/"
            + quote(str(pub["share_id"]), safe="")
            + "/pages"
            + ("?" + urlencode(context_query) if context_query else "")
        )
        if space_reader_enabled()
        else None,
    )
    return ("\n" + tag).encode("utf-8")


def _nearby_url(ctx: ReaderContext, page: dict | None, context_query: dict) -> str | None:
    from app.artifacts.access import at_least, effective_level
    from app.switches import switch_value

    if page is not None or ctx.actor is None or ctx.read_only or ctx.user is None:
        return None
    if not switch_value("better_search"):
        return None
    pub = ctx.artifact
    if not at_least(effective_level(ctx.user, pub), "read"):
        return None
    origin = main_origin()
    if not origin:
        return None
    query = urlencode({**context_query, "view": "connections"})
    return f"{origin}/artifacts/{quote(str(pub['id']), safe='')}?{query}#pd-nearby"


def _serves_sheet(ctx: ReaderContext, number: Any) -> bool:
    if ctx.artifact.get("content_kind") != "sheet" or number is None:
        return False
    return _version_source(ctx, int(number)) == "sheet"


NUMBERS_DATA_MODES = ("shared", "viewer")
DIRECT_NUMBERS_UNAVAILABLE = (
    "This report computes your numbers when you open it; saved-result inspection is unavailable."
)


def verifiable_numbers_capability(artifact: dict, *, signed_in: bool, version: Any = None, live: Any = None) -> bool:
    from app.instance_config import get_metric_governance_enabled

    if not get_metric_governance_enabled() or not signed_in:
        return False
    if (artifact.get("data_mode") or "none") not in NUMBERS_DATA_MODES:
        return False
    number = artifact.get("head_version") if version is None else version
    if number is None:
        return False
    from src.repositories import artifacts_repo

    row = artifacts_repo().get_version(artifact["id"], int(number))
    if not (row or {}).get("queries_metrics"):
        return False
    return not _direct_open_offered_for(artifact, live)


def _direct_open_offered_for(artifact: dict, live: Any = None) -> bool:
    from src.artifacts import manifest_cache

    if (artifact.get("data_mode") or "none") != "viewer" or not manifest_cache.enabled():
        return False
    if live is None:
        from src.artifacts.live_data import live_data_service

        live = live_data_service()
    try:
        from src.artifacts import certified_input_live

        return certified_input_live.direct_eligible(live, artifact, live.manifest(artifact))
    except Exception:
        log.warning("artifacts: could not tell whether %s opens directly", artifact.get("id"), exc_info=True)
        return False


def _has_verifiable_numbers(ctx: ReaderContext) -> bool:
    return verifiable_numbers_capability(ctx.artifact, signed_in=ctx.actor is not None)


def _record_read(ctx: ReaderContext, version_number: int, *, source: str = "page", recent: bool = True) -> None:
    """Best-effort readership recording (spec §3, off by default).

    Reader identity mirrors :attr:`ReaderContext.service_actor`: a signed-in
    user's id, or — for a public-link caller — ``anonymous=True`` with no
    identity at all.
    """
    if not ctx.read_only:
        try:
            _service().record_read(
                artifact_id=ctx.artifact_id,
                version_number=version_number,
                user_id=(ctx.actor or {}).get("id") if ctx.actor is not None else None,
                anonymous=ctx.actor is None and ctx.guest is None,
                source=source,
                guest_id=ctx.guest.guest_id if ctx.guest is not None else None,
            )
        except Exception:
            log.exception("readership recording failed for artifact=%s", ctx.artifact_id)
    if recent:
        recent_opens.record_reader_open(ctx, source)
    _audit_view(ctx, version_number, source)
    # Usage telemetry (spec 2026-09-26 §2): its own 15-minute dedupe, for
    # every artifact while telemetry is on, whatever `readership_enabled`
    # says. `emit` never raises. Never for a view-as open (`read_only`): an
    # admin looking AS someone is not that person reading, so exporting the
    # viewed-as identity (or counting the read) would be false.
    if not ctx.read_only:
        usage_telemetry.emit(
            usage_telemetry.EVENT_READ,
            ctx.artifact,
            actor=ctx.actor if ctx.guest is None else ctx.service_actor,
            attributes={"agnes.read.route": source, "agnes.artifact.version": version_number},
        )
        reader_id = (ctx.actor or {}).get("id")
        reader_email = (ctx.actor or {}).get("email") or (ctx.user.get("email") if isinstance(ctx.user, dict) else None)
        reader_key = (
            product_events.person_id_for(reader_email)
            if reader_email
            else f"guest-{ctx.guest.guest_id}"
            if ctx.guest is not None
            else f"user:{reader_id}"
            if reader_id
            else "anon"
        )
        product_events.record(
            "artifact.opened",
            actor=ctx.actor,
            actor_kind=("guest" if ctx.guest is not None else "anonymous") if ctx.actor is None else None,
            object_id=ctx.artifact_id,
            client_kind="web" if ctx.actor is None else None,
            source_ref=("artifact_read", f"{ctx.artifact_id}:{reader_key}:{int(time.time() // 900)}"),
            attrs={"route": source},
        )
    _mark_user_grant_seen(ctx)


def _audit_view(ctx: ReaderContext, version_number: int, source: str) -> None:
    if ctx.guest is not None and not ctx.read_only:
        if _VIEW_AUDIT_GATE.should_log((ctx.guest.quota_key, ctx.artifact_id)):
            log_safe(
                user_id=None,
                action="artifact.view",
                resource=f"artifact:{ctx.artifact_id}",
                params={"version": version_number, "route": source, "guest_id": ctx.guest.guest_id},
            )
        return
    if ctx.actor is None or ctx.read_only:
        return
    user_id = str(ctx.actor.get("id") or "")
    if not user_id or not _VIEW_AUDIT_GATE.should_log((user_id, ctx.artifact_id)):
        return
    log_safe(
        user_id=user_id,
        action="artifact.view",
        resource=f"artifact:{ctx.artifact_id}",
        params={"version": version_number, "route": source},
    )


def _mark_user_grant_seen(ctx: ReaderContext) -> None:
    """Clear a signed-in direct grantee's "New" badge on their first open
    (fix round 1, CRITICAL 1).

    Deliberately NOT gated on ``readership_enabled`` — that switch is off by
    default (spec §3), so a badge that only cleared through
    ``record_read``/``artifact_reads`` would never clear on most artifacts.
    ``seen_at`` is its own, always-on marker. Best-effort, same as the
    readership call above: an anonymous public-link reader has no grant to
    clear, and a repository failure here must never fail the document
    response it rides on.

    ``ctx.read_only`` means an admin "view as" open — not the grantee's own
    read — so it must never clear the grantee's badge on the grantee's
    behalf (final-review finding B5).
    """
    if ctx.read_only:
        return
    if ctx.actor is None:
        return
    user_id = ctx.actor.get("id")
    if not user_id:
        return
    try:
        from src.repositories import artifacts_repo

        artifacts_repo().mark_user_grant_seen(ctx.artifact_id, user_id)
    except Exception:
        log.exception("marking artifact_user_grants.seen_at failed for artifact=%s", ctx.artifact_id)


class _Primed:
    """An object-store iterator whose first chunk was already read.

    A class rather than a generator so :func:`_bounded`'s ``close()`` reaches
    the underlying (already opened) store iterator even when the response is
    abandoned before this wrapper yields anything.
    """

    def __init__(self, first: bytes, rest: Iterator[bytes]) -> None:
        self._first: bytes | None = first
        self._rest = rest

    def __iter__(self) -> _Primed:
        return self

    def __next__(self) -> bytes:
        if self._first is not None:
            first, self._first = self._first, None
            return first
        return next(self._rest)

    def close(self) -> None:
        close = getattr(self._rest, "close", None)
        if callable(close):
            close()


def _open_document(ctx: ReaderContext, number: int, *, source: str) -> Iterator[bytes]:
    """Open one version's HTML and record the read — in that order.

    The store iterator is lazy, so the first chunk is pulled here: a blob
    that has gone missing becomes a clean ``404`` before any response
    starts, and — the point — is NOT counted as a read (nor fires the
    readership webhook). A read is recorded only once the object has
    actually been fetched.
    """
    iterator = _service().read_html(ctx.artifact_id, number)
    try:
        first = next(iterator)
    except StopIteration:
        first = b""
    except KeyError as exc:
        raise NotFound("the stored document is missing from the object store") from exc
    _record_read(ctx, number, source=source)
    return _Primed(first, iterator)


def _data_tail(
    ctx: ReaderContext,
    number: int | None,
    *,
    screen: bool = False,
    draft_load: str = "",
    version: dict | None = None,
) -> bytes | None:
    tags = _data_tags(ctx, number, screen=screen, draft_load=draft_load, version=version)
    return tags[1] if tags is not None else None


def _prepared_early(ctx: ReaderContext) -> bool:
    from src.artifacts import prepared_numbers
    from src.repositories import use_pg

    return (
        not ctx.read_only
        and (ctx.artifact.get("data_mode") or "none") == "viewer"
        and prepared_numbers.enabled()
        and use_pg()
    )


def _data_tags(
    ctx: ReaderContext,
    number: int | None,
    *,
    screen: bool = False,
    draft_load: str = "",
    version: dict | None = None,
) -> tuple[bytes, bytes] | None:
    """The live-data helper tag and this reader's data token, or nothing.

    Minted here and only here, for a SIGNED-IN reader of an artifact that
    actually has live data (spec §2.3). An anonymous link holder gets the
    document and no token — not a token that would be refused, no
    token at all, so nothing on the page even suggests a channel they do not
    have.
    """
    pub = ctx.artifact
    forms = bool(pub.get("form_responses"))
    shown = number if number is not None else pub.get("head_version")
    if ctx.guest is not None:
        if shown is None or not _may_comment_now(ctx):
            return None
        tail = _forms_only_tail(ctx, int(shown), draft_load=draft_load)
        return (b"", tail) if tail else None

    def _bare() -> tuple[bytes, bytes] | None:
        if not forms:
            return None
        tag = pages.live_data_script_tag(
            str(pub["share_id"]), "", form_responses=True, version=shown, draft_load=draft_load
        )
        return b"", ("\n" + tag).encode("utf-8")

    if (pub.get("data_mode") or "none") == "none":
        return _bare()
    if ctx.actor is None or not ctx.actor.get("id"):
        from app.artifacts.reader_auth import public_snapshot_allowed

        if public_snapshot_allowed(pub):
            tag = pages.live_data_script_tag(
                str(pub["share_id"]), "", public_snapshot=True, form_responses=forms, version=shown, screen=screen
            )
            starter = pages.live_data_starter_tag(str(pub["share_id"]), "")
            return starter.encode("utf-8"), ("\n" + tag).encode("utf-8")
        return _bare()
    version = version or _version_for_token(ctx, number)
    data_number = reader_version(pub)
    head = version if (version or {}).get("number") == data_number else _version_for_token(ctx, data_number)
    if not ctx.binding:
        # A reader identity with nothing to bind a token to (an embed code's
        # one-response context) gets no token: an unbound one is refused.
        return _bare()
    token = mint_data_token(
        pub,
        user_id=str(ctx.actor["id"]),
        version_number=(version or {}).get("number"),
        queries_hash=(head or {}).get("queries_hash"),
        read_only=ctx.read_only,
        binding=ctx.binding,
    )
    ttl = data_token_ttl(ctx.binding)
    prepared = _prepared_early(ctx)
    tag = pages.live_data_script_tag(
        str(pub["share_id"]),
        token,
        ttl_s=ttl,
        form_responses=forms,
        version=shown,
        screen=screen,
        draft_load=draft_load,
        prepared=prepared,
    )
    starter = pages.live_data_starter_tag(str(pub["share_id"]), token, prepared=prepared)
    return starter.encode("utf-8"), ("\n" + tag).encode("utf-8")


def _version_for_token(ctx: ReaderContext, number: int | None) -> dict | None:
    """The version row the token is bound to — best effort.

    A missing row is not an error here: it mints ``qh=""``, which
    ``verify_data_token`` compares against the same missing head and so
    still accepts; the other checks (artifact, share generation, current
    access) do not depend on the row at all.
    """
    from src.repositories import artifacts_repo

    wanted = number if number is not None else ctx.artifact.get("head_version")
    if wanted is None:
        return None
    try:
        return artifacts_repo().get_version(ctx.artifact_id, int(wanted))
    except Exception:  # pragma: no cover - a repo that cannot answer is not a reason to refuse the page
        log.debug("artifacts: could not read version %s for the data token", wanted, exc_info=True)
        return None


def _present_tail(ctx: ReaderContext, *, head: bool = False, entry: str | None = None) -> bytes:
    """The presenter tags (spec §3), appended on every route `_tail` covers.

    Independent of the reader-menu setting: entry is also possible via the
    ``#present`` URL fragment, which never reaches the server, so the
    scripts must be on the page whether or not the menu is.

    ``start`` auto-enters only on the head route (``head=True``): a numbered
    version link is read as a document, so there it is sent as
    ``available`` -- the menu item and ``#present`` still work.
    """
    presentation = str(ctx.artifact.get("presentation") or "available")
    if presentation == "start" and not head:
        presentation = "available"
    tag = pages.present_script_tag(str(ctx.artifact["share_id"]), presentation=presentation, entry=entry)
    return ("\n" + tag).encode("utf-8")


def _final_instruction() -> str:
    from app.switches import switch_value

    if not lifecycle.status_enabled():
        return ""
    if switch_value("artifact_settings_redesign"):
        return (
            "Final marks a completed creation phase; ordinary edit permissions still apply, and updates keep the "
            "Final status.\n"
        )
    return 'Stop if the artifact status is "final" (its versions are frozen).\n'


def _iso_expiry(value: Any) -> str | None:
    """``expires_at`` as a T-separated ISO-8601 string, or ``None``.

    ``.isoformat()`` rather than ``str()``: a Postgres ``timestamptz`` comes
    back as a ``datetime`` whose ``str()`` is space-separated
    (``2027-01-01 00:00:00+00:00``), which Safari's ``Date`` constructor
    fails to parse -- the one form every engine agrees on is the ``T`` form
    both the status bar's ``data-expires-at`` and ``/meta`` now emit.
    """
    if not value:
        return None
    isoformat = getattr(value, "isoformat", None)
    return isoformat() if callable(isoformat) else str(value)


def _status_tail(ctx: ReaderContext, number: int | None) -> bytes:
    """The status-bar tag (design spec §2), appended on every route
    :func:`_tail` covers, and separately by ``/review/frame``.

    Always appended, even when no bar applies yet: the script stays inert
    until ``status``/``expires_at``/a viewer-mode hold say otherwise, and it
    can then show a bar without a reload when state changes (Task 12's
    ``AgnesStatusBar.collapse`` also depends on the script being on every
    such route).
    """
    pub = ctx.artifact
    owner_id = pub.get("owner_user_id")
    owner_name = "the owner"
    owner_email: str | None = None
    signed_in = ctx.actor is not None
    if owner_id:
        from src.repositories import users_repo

        row = users_repo().get_by_id(str(owner_id))
        if row:
            owner_name = str(person_label(row, signed_in=signed_in, fallback=owner_name))
            if signed_in:
                owner_email = row.get("email")

    from app.artifacts.access import at_least

    may_finalize = ctx.actor is not None and at_least(ctx.level, "manage")

    hold_state: str | None = None
    hold_message: str | None = None
    if (pub.get("data_mode") or "none") == "viewer" and ctx.actor is not None and ctx.actor.get("id"):
        version_number = number if number is not None else pub.get("head_version")
        if version_number is not None:
            from src.artifacts.code_review import viewer_hold

            # Read-only: this runs on a document GET, which must never
            # queue a review; the live-data routes schedule it instead.
            hold = viewer_hold(reader_view(pub), version_number, schedule=False)
            if hold:
                hold_state = hold["state"]
                hold_message = hold["message"]
                readers = readers_message(pub, int(version_number), hold["state"]) if may_finalize else None
                if readers:
                    hold_message = f"{hold_message} {readers}"

    support_url: str | None = None
    from app.instance_config import get_instance_support

    if get_instance_support():
        origin = main_origin()
        if origin:
            support_url = origin + "/"

    origin_for_detail = main_origin()
    detail_url = (
        origin_for_detail + "/artifacts/" + str(pub.get("id") or "") + "#pd-status" if origin_for_detail else ""
    )

    from app.instance_config import artifacts_config

    status_bars_cfg = artifacts_config()
    status_on = lifecycle.status_enabled()
    tag = pages.status_bar_script_tag(
        status=str(pub.get("status") or "draft") if status_on else pages.STATUS_NONE,
        owner_name=owner_name,
        owner_email=owner_email,
        may_finalize=may_finalize,
        detail_url=detail_url,
        expires_at=_iso_expiry(pub.get("expires_at")) if status_on else None,
        hold_state=hold_state,
        hold_message=hold_message,
        support_url=support_url,
        expiry_warning_days=status_bars_cfg.get("status_bars_expiry_warning_days", 14),
        draft_mode=status_bars_cfg.get("status_bars_draft_mode", "badge"),
        connect_base=origin_for_detail + "/settings/connections?source=" if origin_for_detail else None,
        markdown_url=_status_markdown_url(ctx, number),
    )
    return ("\n" + tag).encode("utf-8")


def _status_markdown_url(ctx: ReaderContext, number: int | None) -> str | None:
    shown = number if number is not None else ctx.artifact.get("head_version")
    if shown is None:
        return None
    return f"/p/{quote(ctx.share_id, safe='')}/export/markdown?v={int(shown)}"


def _tail(
    ctx: ReaderContext,
    request: Request,
    number: int | None = None,
    *,
    head: bool = False,
    data: tuple[bytes, bytes] | None = None,
) -> bytes | None:
    """Everything appended to a document response, in one place.

    ``head`` marks the head route ``/p/{s}``, the only one where
    ``presentation="start"`` auto-enters.
    """
    from src.repositories import artifact_spaces_repo

    enabled = space_reader_enabled()
    parent = resolve_space_context(request, ctx) if enabled else None
    home = artifact_spaces_repo().get(ctx.artifact_id) if enabled else None
    parts = [
        part
        for part in (
            _space_tail(ctx, parent=parent, home=home),
            _tree_tail(ctx, parent, None) if head else None,
            _map_tail(ctx, request, version=number),
            _menu_tail(ctx, request, number, head=head, space_parent=parent, space_home=home is not None),
            _present_tail(ctx, head=head),
            _status_tail(ctx, number),
            data[1] if data is not None else None,
        )
        if part
    ]
    return b"".join(parts) if parts else None


def _engagement_tail(
    ctx: ReaderContext, request: Request, version_number: int | None, *, page_id: str | None = None
) -> bytes:
    if ctx.read_only or ctx.guest is not None:
        return b""
    try:
        utm = parse_utm(request.query_params)
        if ctx.actor is not None:
            user_id = str(ctx.actor.get("id") or "")
            if (
                not user_id
                or not _measured_by_name(ctx)
                or not engagement.measuring_open(ctx.artifact)
                or not _under_limit(
                    engagement.TOKEN_RATE_LIMIT, "artifact-engagement-token-named", user_id, ctx.share_id
                )
            ):
                return b""
            token, config = engagement.mint_named_visit(
                ctx.artifact,
                user_id=user_id,
                binding=ctx.binding,
                version_number=version_number,
                page_id=page_id,
                utm=utm,
            )
        else:
            from app.auth.rate_limit import _client_ip_key

            if not engagement.link_open(ctx.artifact) or not _under_limit(
                engagement.TOKEN_RATE_LIMIT, "artifact-engagement-token", _client_ip_key(request), ctx.share_id
            ):
                return b""
            token, config = engagement.mint_visit(ctx.artifact, version_number=version_number, page_id=page_id, utm=utm)
        tag = pages.engagement_script_tag(
            ctx.share_id,
            token=token,
            report_seconds=config["report_seconds"],
            idle_seconds=config["idle_seconds"],
            utm=utm,
        )
    except Exception:
        log.warning("engagement tag failed for artifact=%s", ctx.artifact_id, exc_info=True)
        return b""
    return ("\n" + tag).encode("utf-8")


def _presence_tail(
    ctx: ReaderContext, version_number: int | None, *, page_id: str | None = None, allow_code: bool = False
) -> bytes:
    from app.artifacts import presence

    if ctx.guest is not None:
        return b""
    try:
        tag = presence.script_tag(ctx, version_number, page_id, allow_code=allow_code)
    except Exception:
        log.warning("live cursors tag failed for artifact=%s", ctx.artifact_id, exc_info=True)
        return b""
    return ("\n" + tag).encode("utf-8") if tag else b""


def _watch_tail(ctx: ReaderContext, request: Request) -> bytes:
    try:
        tag = version_watch.script_tag(ctx, request, screen=viewer_links.screen_from(request.query_params))
    except Exception:
        log.warning("version watch tag failed for artifact=%s", ctx.artifact_id, exc_info=True)
        return b""
    return ("\n" + tag).encode("utf-8") if tag else b""


def _map_tail(ctx: ReaderContext, request: Request, *, page_id: str | None = None, version: int | None = None) -> bytes:
    from app.artifacts.space_map_reader import script

    return script(request, ctx, page_id=page_id, version=version)


def _tree_tail(ctx: ReaderContext, parent: dict | None, current: str | None) -> bytes:
    from src.artifacts import page_tree
    from src.artifacts.pages import home_page_id
    from src.knowledge_import import settings as import_settings
    from src.repositories import artifact_pages_repo

    if not (page_tree.enabled() and space_reader_enabled()) or ctx.artifact.get("head_version") is None:
        return b""
    own = home_page_id(ctx.artifact_id)
    rows, truncated = artifact_pages_repo().sidebar_pages(
        ctx.artifact_id, current, import_settings.page_tree_max_nodes()
    )
    rows = [r for r in rows if r["id"] != own and r.get("trashed_at") is None]
    if not rows:
        return b""
    known = {r["id"] for r in rows}
    nodes: list[dict] = [
        {
            "id": own,
            "title": str(ctx.artifact.get("title") or "Home"),
            "url": _context_path("/p/" + quote(ctx.share_id, safe=""), parent),
            "parent": None,
        }
    ]
    for row in page_tree.depth_first(rows):
        up = row.get("parent_page_id")
        nodes.append(
            {
                "id": row["id"],
                "title": str(row["title"]),
                "url": _context_path(_page_path(ctx, row["id"]), parent),
                "parent": up if up in known and up != row["id"] else own,
            }
        )
    more = _context_path("/p/" + quote(ctx.share_id, safe="") + "/pages", parent) if truncated else None
    return pages.page_tree_sidebar(nodes, current if current is not None else own, more_url=more).encode("utf-8")


def _space_tail(ctx: ReaderContext, *, parent: dict | None, home: dict | None) -> bytes | None:
    if parent is None and home is None:
        return None
    tag = pages.space_reader_script_tag(
        str(ctx.artifact["share_id"]),
        parent=parent,
        authored_home=home is not None and home.get("home_mode", "authored") == "authored",
        space_scope=home is not None,
        home_title=str(ctx.artifact.get("title") or "Space") if home is not None else None,
        current_title=str(ctx.artifact.get("title") or "Document"),
        navigation_enabled=bool(
            parent.get("navigation_enabled", True) if parent else (home or {}).get("navigation_enabled", True)
        ),
    )
    return ("\n" + tag).encode("utf-8")


def _staying(request: Request, share_id: str) -> bool:
    chosen = request.cookies.get(cookie_name(request, viewer_links.stay_cookie(share_id)))
    return chosen == viewer_links.stay_mark(viewer_links.reader_path(request))


def _keep_stay(response: Response, request: Request, share_id: str) -> None:
    set_reader_cookie(
        response,
        request,
        viewer_links.stay_cookie(share_id),
        viewer_links.stay_mark(viewer_links.reader_path(request)),
        max_age=viewer_links.STAY_COOKIE_MAX_AGE,
        httponly=True,
    )


def _keeps_stay(func):
    @functools.wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        response = func(*args, **kwargs)
        request = kwargs.get("request")
        ctx = kwargs.get("ctx")
        if (
            isinstance(response, Response)
            and isinstance(request, Request)
            and isinstance(ctx, ReaderContext)
            and viewer_links.opened_in_tab(request)
            and not viewer_links.printing_once(request)
            and _staying(request, ctx.share_id)
        ):
            _keep_stay(response, request, ctx.share_id)
        return response

    return wrapper


def _follow_on_open(ctx: ReaderContext, request: Request) -> None:
    try:
        from src.artifacts.follows import follow_on_open

        follow_on_open(
            headers=request.headers, actor=ctx.actor, user=ctx.user, artifact=ctx.artifact, read_only=ctx.read_only
        )
    except Exception:
        log.warning("following on open failed for artifact=%s", ctx.artifact_id, exc_info=True)


_CONFLUENCE_CLOUD_ID = re.compile(r"[A-Za-z0-9-]{8,64}")
_CONFLUENCE_PAGE_ID = re.compile(r"[0-9]{1,20}")


def _confluence_missing(request: Request) -> Response:
    from src.knowledge_import import settings as import_settings

    page = request.path_params.get("page_id", "")
    site = import_settings.allowed_site()
    original = (
        f"https://{site}/wiki/pages/viewpage.action?pageId={page}"
        if site and _CONFLUENCE_PAGE_ID.fullmatch(str(page))
        else None
    )
    response = HTMLResponse(pages.confluence_page_missing(original), status_code=404)
    apply_chrome_headers(response)
    response.headers["content-security-policy"] = GATE_CSP
    response.headers["cache-control"] = "private, no-store"
    return response


@router.get("/p/confluence/{cloud_id}/{page_id}", dependencies=[Depends(_require_host_scope)])
def confluence_page_link(request: Request, cloud_id: str, page_id: str) -> Response:
    from src.artifacts import page_tree
    from src.repositories import knowledge_imports_repo

    page_tree.require_enabled()
    if not _CONFLUENCE_CLOUD_ID.fullmatch(cloud_id) or not _CONFLUENCE_PAGE_ID.fullmatch(page_id):
        return _confluence_missing(request)
    mapped = knowledge_imports_repo().imported_page(cloud_id, page_id)
    if (
        mapped is None
        or mapped["artifact_status"] == "trashed"
        or (not mapped["is_home"] and (not mapped["page_exists"] or mapped["page_trashed_at"] is not None))
    ):
        return _confluence_missing(request)
    share_id = str(mapped["share_id"])
    target = "/p/" + quote(share_id, safe="")
    if not mapped["is_home"]:
        target += "/pages/" + quote(str(mapped["page_id"]), safe="")
    try:
        resolve_reader_context(request, share_id, need="read")
    except HandoffRequired as challenge:
        return _handoff_response(request, challenge, document=True, return_to=target)
    except (ReaderChallenge, ArtifactError):
        return _confluence_missing(request)
    response = RedirectResponse(target, status_code=302)
    apply_chrome_headers(response)
    response.headers["cache-control"] = "private, no-store"
    return response


@router.get("/p/{share_id}", dependencies=[Depends(_require_host_scope)])
@_content_route
@_keeps_stay
def head_document(request: Request, ctx: ReaderContext = _READ) -> Response:
    """The head version, streamed, with the reader menu appended (spec §8.5)."""
    pub = ctx.artifact
    if pub.get("head_version") is None:
        raise NotFound("this artifact has no live version")
    forward = _viewer_forward(request, ctx, viewer_links.Place())
    if forward is not None:
        if ctx.user is not None and request.query_params.get(viewer_links.STAY) != "1":
            _follow_on_open(ctx, request)
        return forward
    index = _space_index_response(request, ctx)
    if index is not None:
        return index
    guest = _guest_reader(request, ctx)
    if guest is not None:
        return guest
    stream = _delivered(
        _linked(
            _open_document(ctx, pub["head_version"], source="page"), pub, _version_source(ctx, pub["head_version"])
        ),
        ctx,
        pub["head_version"],
    )
    _follow_on_open(ctx, request)
    data = _data_tags(ctx, pub["head_version"], screen=viewer_links.screen_from(request.query_params))
    return _document_response(
        stream,
        request=request,
        tail=(_tail(ctx, request, pub["head_version"], head=True, data=data) or b"")
        + _engagement_tail(ctx, request, pub["head_version"])
        + _presence_tail(ctx, pub["head_version"])
        + _watch_tail(ctx, request),
        head=(data[0] if data is not None else b"")
        + _document_scripts()
        + _preview_snippet(ctx)
        + _ai_snippet(ctx, pub["head_version"]),
        embeds=_embed_plan(request, pub),
    )


def _viewer_frame_unlocks(request: Request, ctx: ReaderContext, origin: str) -> bool:
    from app.artifacts.access import at_least
    from src.artifacts.secrets import password_active

    if not password_active(ctx.artifact) or at_least(ctx.level, "manage"):
        return True
    return viewer_links.same_site(request.url.hostname or "", urlsplit(origin).hostname or "")


def _opens_full_page(artifact: dict) -> bool:
    return artifact.get("open_as") == "full_page"


def _viewer_forward(request: Request, ctx: ReaderContext, place: viewer_links.Place) -> Response | None:
    if not viewer_links.opened_in_tab(request) or viewer_links.printing_once(request):
        return None
    if request.query_params.get(viewer_links.STAY) == "1":
        stay = RedirectResponse(viewer_links.without_stay(request), status_code=302)
        apply_chrome_headers(stay)
        stay.headers["cache-control"] = "no-store"
        _keep_stay(stay, request, ctx.share_id)
        return stay
    if ctx.guest is not None:
        return None
    unlocked = request.cookies.get(cookie_name(request, viewer_links.UNLOCKED_COOKIE)) == viewer_links.stay_mark(
        ctx.share_id
    )
    if _staying(request, ctx.share_id) or (viewer_links.moving_inside_reader(request) and not unlocked):
        return None
    from app.instance_config import get_artifact_viewer_enabled

    origin = main_origin()
    if not origin or ctx.read_only or not get_artifact_viewer_enabled():
        return None
    if not _viewer_frame_unlocks(request, ctx, origin):
        return None
    place = replace(
        place,
        tags=viewer_links.tags_from(request.query_params),
        space=viewer_links.space_from(request.query_params),
        screen=viewer_links.screen_from(request.query_params),
        lang=viewer_links.lang_from(request.query_params),
    )
    if ctx.user is not None:
        from app.artifacts.access import effective_level

        if (ctx.binding or {}).get("sb") != "cookie" or effective_level(ctx.user, ctx.artifact) is None:
            return None
        target = viewer_links.viewer_url(
            origin, str(ctx.artifact["id"]), place, full_page=_opens_full_page(ctx.artifact)
        )
    else:
        member = request.cookies.get(cookie_name(request, viewer_links.MEMBER_COOKIE))
        if not (member or unlocked) or not viewer_links.opened_in_tab(request, strict=True):
            return None
        target = viewer_links.probe_url(origin, ctx.share_id, place)
    response = RedirectResponse(target, status_code=302)
    apply_chrome_headers(response)
    response.headers["cache-control"] = "no-store"
    if unlocked:
        delete_reader_cookie(response, request, viewer_links.UNLOCKED_COOKIE)
    return response


def _guest_owner_name(ctx: ReaderContext) -> str:
    owner_id = ctx.artifact.get("owner_user_id")
    row = None
    if owner_id:
        from src.repositories import users_repo

        row = users_repo().get_by_id(str(owner_id))
    return str(person_label(row, signed_in=False, fallback="the owner"))


def _guest_validity(pub: dict) -> dict | None:
    from app.switches import switch_value

    iso = _iso_expiry(pub.get("expires_at"))
    if (
        not iso
        or pub.get("status") == "trashed"
        or not switch_value("artifact_settings_redesign")
        or not lifecycle.status_enabled()
    ):
        return None
    try:
        moment = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    remaining = moment - datetime.now(UTC)
    if remaining > timedelta(days=_service().effective_reminder_days(pub)):
        return None
    return {"date": iso, "ended": remaining <= timedelta(0)}


def _guest_contents(ctx: ReaderContext, page_id: str | None) -> list[dict]:
    from src.artifacts import page_tree
    from src.repositories import RequiresPostgresBackend, artifact_pages_repo, artifact_spaces_repo

    if not space_reader_enabled():
        return []
    try:
        space = artifact_spaces_repo().get(ctx.artifact_id)
    except RequiresPostgresBackend:
        return []
    navigation = space.get("navigation_enabled", True) if space else ctx.artifact.get("reader_menu")
    if not navigation:
        return []

    try:
        listed = artifact_pages_repo().list(ctx.artifact_id)
    except RequiresPostgresBackend:
        return []
    rows = [dict(row) for row in listed if row.get("trashed_at") is None and row.get("head_version") is not None]
    if not rows:
        return []
    depth_of: dict[str, int] = {}
    if page_tree.enabled():
        rows = [dict(row) for row in page_tree.depth_first(rows)]
        depth_of = page_tree.depths(rows)
    items = [{"title": str(ctx.artifact["title"]), "url": "/p/" + quote(ctx.share_id, safe=""), "current": not page_id}]
    for row in rows[:200]:
        items.append(
            {
                "title": str(row["title"]),
                "url": _page_path(ctx, row["id"]),
                "depth": depth_of.get(row["id"], 0) + 1,
                "current": row["id"] == page_id,
            }
        )
    return items


def _guest_reader(
    request: Request,
    ctx: ReaderContext,
    *,
    number: int | None = None,
    page_id: str | None = None,
    page_version: int | None = None,
) -> Response | None:
    if ctx.read_only or viewer_links.printing_once(request) or not viewer_links.opened_in_tab(request, strict=True):
        return None
    from app.artifacts.access import effective_level

    if ctx.user is not None and effective_level(ctx.user, ctx.artifact) is not None:
        return None
    from app.instance_config import get_artifact_viewer_enabled, get_instance_name, get_instance_theme
    from app.web.look import look_mode
    from src.artifacts.reader_menu import READER_MENU_ITEMS

    pub = ctx.artifact
    head = pub.get("head_version")
    if head is None or not (get_artifact_viewer_enabled() or ctx.guest is not None):
        return None
    draft_reader = _draft_reader(ctx) if _may_comment_now(ctx) else ""
    resumed = None
    if number is None and not page_id and draft_reader and request.query_params.get("latest") != "1":
        resumed = _resume_draft_version(ctx, draft_reader, int(head))
        number = resumed
    share = quote(ctx.share_id, safe="")
    frame_query: dict[str, str] = {}
    page_title: str | None = None
    shown = number or int(head)
    markdown_url = f"/p/{share}/export/markdown?v={shown}"
    copy_path = f"/p/{share}?latest=1"
    if page_id:
        _page, row = _reader_page(ctx, page_id, page_version)
        page_title = str(row["title"])
        shown = int(row["number"])
        frame_query["page"] = page_id
        frame_query["page_version"] = str(shown)
        markdown_url = _page_path(ctx, page_id) + "/export/markdown?" + urlencode({"version": row["number"]})
        copy_path = _page_path(ctx, page_id)
    elif number:
        frame_query["v"] = str(number)
    else:
        frame_query["v"] = str(shown)
        frame_query["latest"] = "1"
        if viewer_links.screen_from(request.query_params):
            frame_query["refresh"] = "auto"
    frame_query.update(viewer_links.tags_from(request.query_params))
    lang = viewer_links.lang_from(request.query_params)
    if lang:
        frame_query["lang"] = lang
    draft_load = secrets.token_hex(16) if draft_reader else ""
    if draft_load:
        frame_query["dl"] = draft_load
    frame_src = f"/p/{share}/guest/frame" + (f"?{urlencode(frame_query)}" if frame_query else "")
    stored_hidden = pub.get("reader_menu_hidden") or []
    hidden = {key for key in stored_hidden if isinstance(key, str) and key in READER_MENU_ITEMS}
    if not pub.get("reader_menu"):
        hidden |= {"present", "markdown", "copy_for_ai", "xlsx"}
    presentable = str(pub.get("presentation") or "available") != "off"
    passage_url = None
    if "copy_link" not in hidden:
        passage_url = _host_origin() + (_page_path(ctx, page_id, shown) if page_id else f"/p/{share}/v/{shown}")
    sign_in_query = {**({"page": page_id} if page_id else {}), **({"lang": lang} if lang else {})}
    sign_in_url = f"/p/{share}/signin" + (f"?{urlencode(sign_in_query)}" if sign_in_query else "")
    sign_out_csrf = mint_csrf(request) if ctx.guest is not None else ""
    guest_identity = (
        pages.GuestIdentity(
            label=ctx.guest.label,
            csrf_token=sign_out_csrf,
            comments_url=_page_path(ctx, page_id, page_version) + "/review"
            if page_id
            else f"/p/{share}/review" + (f"?v={int(number)}" if number else ""),
            draft_reader=_reader_identity(ctx),
        )
        if ctx.guest is not None
        else None
    )
    xlsx_url = f"/p/{share}/sheet.xlsx?v={shown}" if not page_id and _serves_sheet(ctx, shown) else None
    page = pages.guest_reader_page(
        share_id=ctx.share_id,
        title=str(pub.get("title") or "Untitled"),
        page_title=page_title,
        version=shown,
        latest_version=None if page_id else int(head),
        status=str(lifecycle.visible_status(pub.get("status")) or ""),
        link_ends_at=_iso_expiry(pub.get("public_link_ends_at")),
        valid_until=_guest_validity(pub),
        owner_name=_guest_owner_name(ctx),
        updated_at=pub.get("updated_at"),
        contents=_guest_contents(ctx, page_id),
        frame_src=frame_src,
        sign_in_url=sign_in_url,
        instance_name=get_instance_name(),
        hidden=hidden,
        presentable=presentable,
        markdown_url=markdown_url,
        xlsx_url=xlsx_url,
        copy_url=_host_origin() + copy_path,
        passage_url=passage_url,
        theme=get_instance_theme(),
        look_next=look_mode() == "on",
        theme_head=pages.theme_head(),
        head_prefix=(_preview_snippet(ctx) + _ai_snippet(ctx, number)).decode("utf-8"),
        embeds=embed_support.embeds_enabled(),
        guest=guest_identity,
        signed_in_comments_url=(
            _page_path(ctx, page_id, page_version) + "/review"
            if page_id
            else f"/p/{share}/review" + (f"?v={int(number)}" if number else "")
        )
        if ctx.user is not None
        else None,
        tail="" if page_id or number else _watch_tail(ctx, request).decode("utf-8"),
        draft_reader=draft_reader,
        draft_load=draft_load,
        draft_page=page_id or "",
        resumed=resumed is not None,
    )
    response = HTMLResponse(page)
    apply_chrome_headers(response)
    response.headers["cache-control"] = "no-store"
    if sign_out_csrf:
        set_csrf_cookie(response, request, sign_out_csrf)
        _allow_own_form_origin(response)
    return response


def _space_index_response(request: Request, ctx: ReaderContext) -> Response | None:
    if not space_reader_enabled():
        return None
    from app.artifacts.space_reader import index_url, project_reader_index
    from src.artifacts.errors import InvalidContent
    from src.artifacts.space_index import index_markdown
    from src.repositories import artifact_spaces_repo

    space, memberships = artifact_spaces_repo().index_state(ctx.artifact_id)
    representations = request.query_params.getlist("representation")
    representation = representations[0] if representations else "html"
    if len(representations) > 1 or representation not in {"html", "markdown"}:
        raise InvalidContent("Use representation html or markdown")
    if space is None or space["home_mode"] != "index":
        if representations:
            raise NotFound("this artifact has no effective space index")
        return None
    _require_version_visibility(ctx, int(ctx.artifact["head_version"]))
    queries = request.query_params.getlist("q")
    q = queries[0] if queries else ""
    if len(queries) > 1 or len(q) > 200:
        raise InvalidContent("Use one filter of at most 200 characters")
    values = {}
    for name, default in (("limit", "50"), ("offset", "0")):
        supplied = request.query_params.getlist(name)
        value = supplied[0] if supplied else default
        if len(supplied) > 1 or not re.fullmatch(r"[0-9]{1,6}", value):
            raise InvalidContent("Use a bounded numeric limit and offset")
        values[name] = int(value)
    projection = project_reader_index(
        request, ctx, space, memberships, limit=values["limit"], offset=values["offset"], q=q
    )
    parent = resolve_space_context(request, ctx)

    def url(offset: int, mode: str = representation, query: str = q) -> str:
        return index_url(
            str(ctx.artifact["share_id"]),
            limit=values["limit"],
            offset=offset,
            representation=mode,
            parent=parent,
            q=query,
        )

    previous = url(max(0, values["offset"] - values["limit"])) if values["offset"] else None
    following = url(projection["next_offset"]) if projection["next_offset"] is not None else None
    markdown_url = url(values["offset"], "markdown")
    if representation == "markdown":
        body = index_markdown(projection)
        if previous:
            body += f"\n[Previous documents](<{previous}>)\n"
        if following:
            body += f"\n[Next documents](<{following}>)\n"
        response: Response = PlainTextResponse(body, media_type="text/markdown; charset=utf-8")
    else:
        body = pages.space_index_page(
            projection,
            share_id=str(ctx.artifact["share_id"]),
            previous=previous,
            following=following,
            markdown_url=markdown_url,
            parent=parent,
            q=q,
            filter_url=url(0, "html", ""),
        )
        menu = _menu_tail(
            ctx,
            request,
            ctx.artifact["head_version"],
            head=True,
            space_parent=parent,
            space_home=True,
            copy_path=url(values["offset"], "html"),
            presentation="off",
        )
        response = HTMLResponse(body + (menu.decode("utf-8") if menu else "") + _map_tail(ctx, request).decode("utf-8"))
    apply_chrome_headers(response)
    response.headers["content-security-policy"] = (
        "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; img-src 'self' data:; "
        "frame-src 'none'; form-action 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'"
    )
    response.headers["cache-control"] = "private, no-store"
    response.headers["link"] = f'<{markdown_url}>; rel="alternate"; type="text/markdown"'
    _record_read(ctx, int(ctx.artifact["head_version"]), source="page", recent=False)
    _follow_on_open(ctx, request)
    return response


def _reader_page(ctx: ReaderContext, page_id: str, number: int | None = None) -> tuple[dict, dict]:
    from src.repositories import artifact_pages_repo

    if not space_reader_enabled():
        raise NotFound("Page not found")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", page_id):
        raise NotFound("Page not found")
    head = ctx.artifact.get("head_version")
    if head is None:
        raise NotFound("Artifact has no live version")
    _require_version_visibility(ctx, int(head))
    repo = artifact_pages_repo()
    page = repo.get(ctx.artifact_id, page_id)
    if page is None or page.get("trashed_at") is not None or page.get("head_version") is None:
        raise NotFound("Page not found")
    row = repo.version(page_id, number if number is not None else int(page["head_version"]))
    if row is None or row.get("state") != "live":
        raise NotFound("Page version not found")
    return page, row


def _page_path(ctx: ReaderContext, page_id: str, number: int | None = None) -> str:
    path = "/p/" + quote(ctx.share_id, safe="") + "/pages/" + quote(page_id, safe="")
    return path + (f"/v/{number}" if number is not None else "")


def _context_path(path: str, parent: dict | None) -> str:
    return path + ("?" + urlencode(pages.space_context_query(parent)) if parent else "")


def _page_home(request: Request, ctx: ReaderContext, number: int | None = None, suffix: str = "") -> Response:
    if not space_reader_enabled():
        raise NotFound("Page not found")
    path = "/p/" + quote(ctx.share_id, safe="")
    if number is not None:
        path += f"/v/{number}"
    path += suffix
    target = _context_path(path, resolve_space_context(request, ctx))
    labels = utm_query(parse_utm(request.query_params))
    if labels:
        target += ("&" if "?" in target else "?") + labels
    target = viewer_links.with_lang(target, viewer_links.lang_from(request.query_params))
    response = RedirectResponse(target, status_code=302)
    apply_chrome_headers(response)
    return response


def _page_stream(
    ctx: ReaderContext, row: dict, *, markdown: bool = False, source: str = "page", record: bool = True
) -> Iterator[bytes]:
    key = row.get("source_key") if markdown else row.get("html_key")
    if not key:
        raise NotFound("Page content not found")
    try:
        iterator = iter(_service().store.iter_bytes(key))
        first = next(iterator, b"")
    except KeyError as exc:
        raise NotFound("Page content not found") from exc
    if record:
        _record_read(ctx, int(ctx.artifact["head_version"]), source=source, recent=not markdown)
    return _Primed(first, iterator)


def _canonical_page_redirect(
    request: Request, ctx: ReaderContext, ref: Any, page_id: str, number: int | None = None
) -> Response | None:
    if ref.is_home or ref.canonical_id == page_id:
        return None
    _reader_page(ctx, ref.canonical_id, number)
    marker = "/pages/" + quote(page_id, safe="")
    tail = request.url.path.split(marker, 1)[1]
    path = _page_path(ctx, ref.canonical_id) + tail
    response = RedirectResponse(path + (f"?{request.url.query}" if request.url.query else ""), status_code=302)
    response.headers["cache-control"] = "private, no-store"
    apply_chrome_headers(response)
    return response


def _page_response(request: Request, ctx: ReaderContext, page_id: str, number: int | None, raw: bool) -> Response:
    ref = resolve_page(ctx.artifact_id, page_id)
    moved = _canonical_page_redirect(request, ctx, ref, page_id, number)
    if moved is not None:
        return moved
    if ref.is_home:
        response = _page_home(request, ctx, number, suffix="/raw" if raw and number is None else "")
        if raw and number is not None:
            response.headers["location"] += ("&" if "?" in response.headers["location"] else "?") + "raw=1"
        return response
    page, row = _reader_page(ctx, page_id, number)
    stream = _page_stream(ctx, row, source="raw" if raw else "page")
    if raw:
        return _document_response(stream, request=request)
    stream = _delivered(
        _linked(stream, ctx.artifact, row.get("source_type", "markdown")), ctx, int(row["number"]), ref.canonical_id
    )
    parent = resolve_space_context(request, ctx)
    path = _context_path(_page_path(ctx, page_id), parent)
    from src.artifacts import page_tree
    from src.repositories import artifact_pages_repo, artifact_spaces_repo

    space = artifact_spaces_repo().get(ctx.artifact_id)
    navigation = bool(
        parent.get("navigation_enabled", True)
        if parent
        else space.get("navigation_enabled", True)
        if space
        else ctx.artifact.get("reader_menu")
    )
    space_scope = bool(space)
    trail: list[dict] = []
    if page_tree.enabled():
        every = artifact_pages_repo().list(ctx.artifact_id)
        trail = [
            {"title": str(a["title"]), "url": _context_path(_page_path(ctx, a["id"]), parent)}
            for a in page_tree.ancestor_rows(every, page["id"])
        ]
    header = pages.space_reader_script_tag(
        ctx.share_id,
        parent=parent,
        authored_home=False,
        navigation_enabled=navigation,
        current_title=str(ctx.artifact.get("title") or "Artifact"),
        page_title=str(row["title"]),
        page_trail=trail,
        space_scope=space_scope,
    ).encode("utf-8")
    menu = _menu_tail(
        ctx,
        request,
        int(row["number"]),
        space_parent=parent,
        copy_path=path,
        page=page,
        presentation="available",
    )
    markdown = _page_path(ctx, page_id) + "/export/markdown?" + urlencode({"version": row["number"]})
    snippet = _document_scripts() + (
        '<link rel="alternate" type="text/markdown" href="'
        + html_mod.escape(markdown, quote=True)
        + '">'
        + pages.favicon_link()
    ).encode("utf-8")
    tail = (
        header
        + _tree_tail(ctx, parent, page["id"])
        + (menu or b"")
        + (_present_tail(ctx, head=False) or b"")
        + _map_tail(ctx, request, page_id=page_id, version=number)
        + _engagement_tail(ctx, request, int(row["number"]), page_id=ref.canonical_id)
        + _presence_tail(ctx, int(row["number"]), page_id=ref.canonical_id)
    )
    return _document_response(
        stream, request=request, tail=tail, head=snippet, embeds=_embed_plan(request, ctx.artifact)
    )


@router.get("/p/{share_id}/map", dependencies=[Depends(_require_host_scope)])
def reader_space_map(request: Request, ctx: ReaderContext = _READ) -> Response:
    from app.artifacts.space_map_reader import native_html, project
    from src.artifacts.space_map import require_map_enabled

    require_map_enabled()
    value = project(request, ctx, native=True)
    if value is None:
        raise NotFound("Space map not found")
    response = HTMLResponse(native_html(value))
    apply_chrome_headers(response)
    response.headers["cache-control"] = "private, no-store"
    return response


@router.get("/static/spa/{asset:path}", dependencies=[Depends(_require_host_scope)])
def reader_map_asset(asset: str) -> Response:
    from app.artifacts.space_map_reader import PAGE_MAP_ENTRY, STATIC, bundle
    from src.artifacts.space_map import map_enabled

    allowed: set[str] = set()
    if map_enabled():
        allowed |= bundle()[1]
    if space_reader_enabled():
        allowed |= bundle(PAGE_MAP_ENTRY)[1]
    if asset not in allowed:
        raise NotFound("Map asset not found")
    target = STATIC / "spa" / asset
    if not target.is_file():
        raise NotFound("Map asset not found")
    response = DisconnectAwareFileResponse(target)
    apply_static_headers(response)
    return response


@router.get("/p/{share_id}/pages", dependencies=[Depends(_require_host_scope)])
@_keeps_stay
def reader_pages(request: Request, ctx: ReaderContext = _READ) -> Response:
    forward = _viewer_forward(request, ctx, viewer_links.Place())
    if forward is not None:
        return forward
    from src.artifacts import page_tree
    from src.artifacts.errors import InvalidContent
    from src.repositories import artifact_pages_repo

    if not space_reader_enabled():
        raise NotFound("Pages not found")
    offsets = request.query_params.getlist("offset")
    offset = offsets[0] if offsets else "0"
    if len(offsets) > 1 or not re.fullmatch(r"[0-9]{1,6}", offset) or int(offset) > 100000:
        raise InvalidContent("Use a bounded page offset")
    parent = resolve_space_context(request, ctx)
    head = ctx.artifact.get("head_version")
    if head is None:
        raise NotFound("Artifact has no live version")
    _require_version_visibility(ctx, int(head))
    rows = artifact_pages_repo().list(ctx.artifact_id)
    queries = request.query_params.getlist("q")
    q = queries[0] if queries else ""
    if len(queries) > 1 or len(q) > 200:
        raise InvalidContent("Use one filter of at most 200 characters")
    filter_enabled = len(rows) > 6 or bool(q)
    page_map = "" if q else _page_map(ctx, rows, parent)
    if q:
        import unicodedata

        def fold(value: str) -> str:
            return "".join(
                char for char in unicodedata.normalize("NFKD", value.casefold()) if not unicodedata.combining(char)
            )

        terms = fold(q).split()
        rows = [row for row in rows if all(term in fold(str(row["title"])) for term in terms)]
    start = int(offset)
    items = [{"title": ctx.artifact["title"], "url": _context_path("/p/" + quote(ctx.share_id, safe=""), parent)}]
    context_rows: list = []
    depth_of: dict[str, int] = {}
    if page_tree.enabled() and not q:
        rows = [dict(row) for row in page_tree.depth_first(rows)]
        depth_of = page_tree.depths(rows)
        context_rows, window = page_tree.window(rows, start, 50)
    else:
        window = rows[start : start + 50]
    for page in (*context_rows, *window):
        if page.get("trashed_at") is None and page.get("head_version") is not None:
            items.append(
                {
                    "title": page["title"],
                    "url": _context_path(_page_path(ctx, page["id"]), parent),
                    "depth": depth_of.get(page["id"], 0),
                }
            )
    base = "/p/" + quote(ctx.share_id, safe="") + "/pages"
    query = pages.space_context_query(parent) if parent else {}
    filter_url = base + ("?" + urlencode(query) if query else "")
    if q:
        query["q"] = q
    previous = base + "?" + urlencode({**query, "offset": max(0, start - 50)}) if start else None
    following = base + "?" + urlencode({**query, "offset": start + 50}) if start + 50 < len(rows) else None
    response = HTMLResponse(
        pages.reader_document_list(
            str(ctx.artifact["title"]) + " · Pages",
            items,
            previous=previous,
            following=following,
            filter_url=filter_url if filter_enabled else None,
            q=q,
            before=page_map,
        )
    )
    apply_chrome_headers(response)
    response.headers["cache-control"] = "private, no-store"
    return response


def _page_map(ctx: ReaderContext, rows: list, parent: dict | None) -> str:
    from app.artifacts.space_map_reader import page_map_html
    from src.artifacts.revision_links import page_graph

    live = [row for row in rows if row.get("trashed_at") is None and row.get("head_version") is not None]
    graph = page_graph(ctx.artifact_id, live)
    if graph is None:
        return ""
    unreachable = set(graph["unreachable"]) if graph["complete"] else set()
    nodes = [
        {
            "id": graph["home"],
            "title": str(ctx.artifact["title"]),
            "url": _context_path("/p/" + quote(ctx.share_id, safe=""), parent),
            "home": True,
            "unreachable": False,
        }
    ] + [
        {
            "id": str(row["id"]),
            "title": str(row["title"]),
            "url": _context_path(_page_path(ctx, str(row["id"])), parent),
            "home": False,
            "unreachable": str(row["id"]) in unreachable,
        }
        for row in live
    ]
    return page_map_html(
        {
            "nodes": nodes,
            "edges": [{"source": source, "target": target} for source, target in graph["edges"]],
            "complete": graph["complete"],
        }
    )


@router.get("/p/{share_id}/pages/{page_id}", dependencies=[Depends(_require_host_scope)])
@_content_route
@_keeps_stay
def reader_page(request: Request, page_id: str, raw: int = 0, ctx: ReaderContext = _READ) -> Response:
    if not raw and viewer_links.valid_id(page_id):
        forward = _viewer_forward(request, ctx, viewer_links.Place(page_id=page_id))
        if forward is not None:
            return forward
        ref = resolve_page(ctx.artifact_id, page_id)
        if not ref.is_home:
            guest = _guest_reader(request, ctx, page_id=ref.canonical_id)
            if guest is not None:
                return guest
    return _page_response(request, ctx, page_id, None, bool(raw))


@router.get("/p/{share_id}/pages/{page_id}/v/{number}", dependencies=[Depends(_require_host_scope)])
@_content_route
@_keeps_stay
def reader_page_version(
    request: Request, page_id: str, number: int, raw: int = 0, ctx: ReaderContext = _READ
) -> Response:
    if not raw and viewer_links.valid_id(page_id):
        forward = _viewer_forward(request, ctx, viewer_links.Place(page_id=page_id, page_version=number))
        if forward is not None:
            return forward
        ref = resolve_page(ctx.artifact_id, page_id)
        if not ref.is_home:
            guest = _guest_reader(request, ctx, page_id=ref.canonical_id, page_version=number)
            if guest is not None:
                return guest
    return _page_response(request, ctx, page_id, number, bool(raw))


@router.get("/p/{share_id}/pages/{page_id}/raw", dependencies=[Depends(_require_host_scope)])
@_content_route
def reader_page_raw(request: Request, page_id: str, version: int | None = None, ctx: ReaderContext = _READ) -> Response:
    return _page_response(request, ctx, page_id, version, True)


@router.get("/p/{share_id}/pages/{page_id}/v/{version}/raw", dependencies=[Depends(_require_host_scope)])
@_content_route
def reader_page_version_raw(request: Request, page_id: str, version: int, ctx: ReaderContext = _READ) -> Response:
    return _page_response(request, ctx, page_id, version, True)


def _rewrite_within(stream: Iterator[bytes], limit: int, rewrite: Callable[[str], str]) -> Iterator[bytes]:
    head: list[bytes] = []
    size = 0
    for chunk in stream:
        head.append(chunk)
        size += len(chunk)
        if size > limit:
            return _Primed(b"".join(head), stream)
    raw = b"".join(head)
    try:
        return iter([rewrite(raw.decode("utf-8")).encode("utf-8")])
    except UnicodeDecodeError:
        return iter([raw])


@router.get("/p/{share_id}/pages/{page_id}/export/markdown", dependencies=[Depends(_require_host_scope)])
@_content_route
def reader_page_markdown(
    request: Request, page_id: str, version: int | None = None, ctx: ReaderContext = _READ
) -> Response:
    ref = resolve_page(ctx.artifact_id, page_id)
    moved = _canonical_page_redirect(request, ctx, ref, page_id, version)
    if moved is not None:
        return moved
    if ref.is_home:
        response = _page_home(request, ctx, suffix="/export/markdown")
        if version is not None:
            response.headers["location"] += ("&" if "?" in response.headers["location"] else "?") + urlencode(
                {"v": version}
            )
        return response
    from app.auth.client_ip import trusted_client_ip

    _, row = _reader_page(ctx, page_id, version)
    client_key = str((ctx.actor or {}).get("id") or trusted_client_ip(request) or "anonymous")
    _service().charge_export(ctx.artifact_id, client_key, once_per=f"page:{page_id}:{row['number']}:markdown")
    from app.instance_config import artifacts_limits
    from src.artifacts import page_links

    stream = _page_stream(ctx, row, markdown=True)
    stream = _rewrite_within(
        stream,
        int(artifacts_limits()["max_link_rewrite_bytes"]),
        lambda text: page_links.rewrite_for_reader(text, ctx.artifact, _service()),
    )
    response = _document_response(stream, request=request)
    response.headers["content-type"] = "text/markdown; charset=utf-8"
    response.headers["content-disposition"] = f'attachment; filename="page-v{row["number"]}.md"'
    return response


@router.get("/p/{share_id}/pages/{page_id}/versions", dependencies=[Depends(_require_host_scope)])
def reader_page_versions(request: Request, page_id: str, ctx: ReaderContext = _READ) -> Response:
    from src.artifacts.errors import InvalidContent
    from src.repositories import artifact_pages_repo

    ref = resolve_page(ctx.artifact_id, page_id)
    moved = _canonical_page_redirect(request, ctx, ref, page_id)
    if moved is not None:
        return moved
    if ref.is_home:
        return _page_home(request, ctx, suffix="/versions")
    page, _ = _reader_page(ctx, page_id)
    parent = resolve_space_context(request, ctx)
    formats = request.query_params.getlist("format")
    if len(formats) > 1 or (formats and formats[0] not in {"html", "json"}):
        raise InvalidContent("Use format html or json")
    versions = artifact_pages_repo().versions(page_id)
    rows = [
        {
            "number": row["number"],
            "title": row["title"],
            "note": row.get("note"),
            "source_type": row.get("source_type", "markdown"),
            "url": _context_path(_page_path(ctx, page_id, int(row["number"])), parent),
        }
        for row in versions
    ]
    if formats == ["json"]:
        response: Response = JSONResponse({"page_id": page_id, "head_version": page["head_version"], "versions": rows})
    else:
        response = HTMLResponse(
            pages.reader_document_list(
                str(page["title"]) + " · Version history",
                [
                    {"title": f"v{row['number']} · {row['title']}", "url": row["url"], "note": row["note"]}
                    for row in rows
                ],
            )
        )
    apply_chrome_headers(response)
    response.headers["cache-control"] = "private, no-store"
    return response


@router.get("/p/{share_id}/cover.{ext}", dependencies=[Depends(_require_host_scope)])
def cover(request: Request, share_id: str, ext: str) -> Response:
    """The cover image of a readable artifact, with its real content type.
    Whoever may not read the document gets a plain 404, never a challenge."""
    if ext not in ("jpg", "png"):
        raise NotFound("no such cover")
    try:
        ctx = resolve_reader_context(request, share_id, need="read")
    except ReaderChallenge as denied:
        raise NotFound("no such cover") from denied
    audience = previews.MEMBER if ctx.guest is None and (ctx.actor or {}).get("id") else previews.PUBLIC
    data, content_type = _service().cover_bytes(ctx.artifact, audience=audience)
    if space_reader_enabled():
        from src.images.variants import coerce_width, variant_bytes

        widths = request.query_params.getlist("w")
        width = coerce_width(widths[0]) if len(widths) == 1 else None
        variant = variant_bytes(data, width) if width is not None else None
        if variant is not None:
            data, content_type = variant, "image/webp"
    response = Response(content=data, media_type=content_type)
    apply_chrome_headers(response)
    response.headers["cache-control"] = "no-store"
    return response


@router.api_route("/p/{share_id}/assets/{sha256}", methods=["GET", "HEAD"], dependencies=[Depends(_require_host_scope)])
async def artifact_asset(request: Request, share_id: str, sha256: str) -> Response:
    from app.artifacts import asset_delivery

    return await asset_delivery.serve(request, share_id, sha256)


@router.get("/p/{share_id}/raw", dependencies=[Depends(_require_host_scope)])
@_content_route
def raw_document(request: Request, download: int = 0, ctx: ReaderContext = _READ) -> Response:
    """The stored bytes, exactly: no menu, no injection, nothing appended.

    ``?download=1`` serves the file as an attachment. By default it redirects
    to a short-lived presigned URL, which keeps a large download off the
    stream semaphore; ``artifacts.download_mode: stream`` serves the same
    bytes through this process for stores a reader's browser cannot reach.
    """
    svc = _service()
    number = ctx.artifact.get("head_version")
    if number is None:
        raise NotFound("this artifact has no live version")
    if download:
        from app.instance_config import effective_download_mode

        if effective_download_mode(getattr(svc, "store", None)) == "stream":
            response = _document_response(_open_document(ctx, number, source="raw"), request=request)
            response.headers["content-disposition"] = _attachment_disposition(ctx.artifact, number)
            return response
        location = svc.presign_download(ctx.artifact_id, number)
        _record_read(ctx, number, source="raw")
        response = RedirectResponse(location, status_code=302)
        apply_chrome_headers(response)
        return response
    return _document_response(_open_document(ctx, number, source="raw"), request=request)


def _attachment_disposition(pub: dict, number: int, extension: str = "html") -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", str(pub.get("title") or "")).strip("-.")[:80] or "artifact"
    return f'attachment; filename="{stem}-v{number}.{extension}"'


XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.get("/p/{share_id}/sheet.xlsx", dependencies=[Depends(_require_host_scope)])
def sheet_workbook(v: int | None = None, ctx: ReaderContext = _READ) -> Response:
    """The published workbook of a Sheet, as an ``.xlsx`` attachment.

    The version is the one this reader would see: the head (which follows
    a pin), or ``?v=N`` when it names a live version. Only published
    versions are ever served. A version that is not a Sheet answers
    ``404 no_workbook``. Delivery follows ``artifacts.download_mode`` like
    ``/raw?download=1``: a presigned redirect, or the bytes through this
    process when the store cannot presign or the mode is ``stream``.
    """
    from app.instance_config import effective_download_mode

    svc = _service()
    if v is not None:
        _require_version_visibility(ctx, v)
        number = v
    else:
        head = ctx.artifact.get("head_version")
        if head is None:
            raise NotFound("this artifact has no live version")
        number = int(head)
    if effective_download_mode(getattr(svc, "store", None)) == "stream":
        try:
            chunks = svc.stream_workbook(ctx.artifact_id, number)
            first = next(chunks, b"")
        except KeyError as exc:
            raise NotFound("the stored workbook is missing from the object store") from exc
        _record_read(ctx, number, source="raw")
        response: Response = StreamingResponse(_bounded(_Primed(first, chunks)), media_type=XLSX_MEDIA_TYPE)
        response.headers["content-disposition"] = _attachment_disposition(ctx.artifact, number, "xlsx")
    else:
        location = svc.presign_download(ctx.artifact_id, number, kind="workbook")
        _record_read(ctx, number, source="raw")
        response = RedirectResponse(location, status_code=302)
    apply_chrome_headers(response)
    response.headers["cache-control"] = "private, no-store"
    return response


@router.get("/p/{share_id}/v/{number}", dependencies=[Depends(_require_host_scope)])
@_content_route
@_keeps_stay
def one_version(request: Request, number: int, raw: int = 0, ctx: ReaderContext = _READ) -> Response:
    """One specific (live) version.

    ``?raw=1`` suppresses the reader menu, matching ``/raw``'s contract for a
    non-head version.
    """
    _require_version_visibility(ctx, number)
    if not raw:
        forward = _viewer_forward(request, ctx, viewer_links.Place(version=number))
        if forward is not None:
            return forward
        guest = _guest_reader(request, ctx, number=number)
        if guest is not None:
            return guest
    stream = _open_document(ctx, number, source="raw" if raw else "page")
    if raw:
        return _document_response(stream, request=request)
    data = _data_tags(ctx, number)
    return _document_response(
        _delivered(_linked(stream, ctx.artifact, _version_source(ctx, number)), ctx, number),
        request=request,
        tail=(_tail(ctx, request, number, data=data) or b"")
        + _engagement_tail(ctx, request, number)
        + _presence_tail(ctx, number),
        head=(data[0] if data is not None else b"") + _document_scripts() + _ai_snippet(ctx, number),
        embeds=_embed_plan(request, ctx.artifact),
    )


@router.get("/p/{share_id}/v/{number}/embed", dependencies=[Depends(_require_host_scope)])
@_content_route
def version_embed(
    request: Request,
    share_id: str,
    number: int,
    c: str = "",
    vs: str = "",
    ask: str = "",
    view: str = "",
    inert: str = "",
    scheme: str = "",
    g: str = "",
) -> Response:
    """One version as a preview the MAIN Agnes origin may frame.

    The compare modal's "Side by side" tab (``/artifacts/{id}``) renders two
    of these next to each other; the companion page ("Ask Agnes") renders
    one in ask mode. Same access as :func:`one_version` (the reader's own
    session, live versions only), but:

    * ``frame-ancestors`` names exactly the main origin and no
      ``X-Frame-Options`` is sent (:func:`app.artifacts.headers.embed_csp`);
      every other reader route stays unframable by it;
    * no reader menu, and — in the plain embed — no live-data token: a
      preview, not a reading session, so ``connect-src`` is ``'none'``;
    * not recorded as a read: the person comparing is managing the
      artifact, not reading it (and the companion page, not its frame, is
      where the reader's session lives).

    ``?c=<code>`` is the cookie-less way in: a one-time code the main origin
    minted (``POST /api/artifacts/{id}/embed-codes``), because a browser does
    not send ``pub_session`` into a frame whose top-level page is another
    site. See :func:`_embed_code_context`. Without ``c`` the reader's own
    session decides, as before.

    ``?ask=1`` asks for ASK MODE, honoured only when ``c`` is a code minted
    with ``purpose="ask"`` — both halves must agree; ``ask=1`` with a plain
    code, with no code, or an ask code opened without the flag, is the plain
    embed above (ignored like an unusable ``vs``, never an error — the safer
    of the two answers, since it hands out nothing). Ask mode renders the
    document the way the reading page ``/p/{s}/v/{n}`` does: the live-data
    tail (:func:`_data_tail` — a read-only data token for this reader, bound
    to the code's credential; viewer-mode data stays behind the approved-
    author and code-review gates exactly as there), ``connect-src`` naming
    the reader host, and ``ask-helper.js`` bound to the main origin, which
    posts the reader's text selections to the companion page and nothing
    else. Still no menu, still not a read.

    ``?vs=<n>`` names the version this one is shown NEXT TO. When the same
    reader may see that version too, the blocks of text that differ are
    listed in an appended JSON island and ``/_static/embed-diff.js`` marks
    them in the rendered page (:func:`_embed_diff_tail`). Anything else about
    ``vs`` -- garbage, the same number, a version the reader may not see --
    is ignored, never an error: the highlight is a hint, the preview is not.

    ``?view=1`` with a code minted for ``purpose="view"`` (while the
    ``artifact_viewer`` switch is on at redemption) is the artifact viewer's
    reading canvas: the reading page's live-data tail (the per-reader data
    routes keep holding rows from a version that is not approved, whatever
    version is shown), ``review-helper.js`` bound to the main origin, and,
    when the code is the reader's own rather than an admin's view-as, the
    open is recorded as a read and measured (engagement, with the "reads are
    recorded" notice when readership is on).
    """
    mode = "embed"
    if g:
        granted = _render_grant_context(share_id, number, g)
        if isinstance(granted, str):
            return _embed_gate_response(request, share_id, granted)
        ctx = granted
        granted_kind = str((ctx.asset_binding or {}).get("sb") or "")
        if granted_kind in ("preview", "render"):
            mode = granted_kind
    elif c:
        redeemed = _embed_code_context(request, share_id, number, c, ask=ask == "1", view=view == "1")
        if isinstance(redeemed, str):
            return _embed_gate_response(request, share_id, redeemed)
        ctx, mode = redeemed
    else:
        ctx = resolve_reader_context(request, share_id, need="read")
    version = _require_version_visibility(ctx, number)
    parent = main_origin()
    readable = _readable_stream(ctx.artifact_id, number, version)
    if readable is None:
        return _embed_gate_response(request, share_id, "unavailable")
    stream = _delivered(_linked(readable, ctx.artifact, version.get("source_type")), ctx, number)
    data = _data_tags(ctx, number, version=version) if mode in ("ask", "view") else None
    head = (_document_scripts() if mode == "view" else b"") + _ai_snippet(ctx, number)
    if scheme in pages.PREVIEW_SCHEMES:
        head = (pages.preview_scheme_script_tag(scheme) + "\n").encode("utf-8") + head
    head = (data[0] if data is not None else b"") + head
    body = _with_head_snippet(stream, head, paper=mode == "view")
    diff_tail = _embed_diff_tail(ctx, number, vs)
    if diff_tail:
        body = _chain(body, diff_tail)
    plan = _embed_plan(request, ctx.artifact, mode=embed_support.FRAMED, parent_origin=parent, inert=inert == "1")
    if plan.tail:
        body = _chain(body, plan.tail)
    presence_tag = b""
    if mode == "ask":
        body = _chain(
            body,
            (data[1] if data is not None else b"") + ("\n" + pages.ask_helper_script_tag(parent)).encode("utf-8"),
        )
    elif mode == "view":
        tail = (
            (data[1] if data is not None else b"")
            + (
                "\n"
                + pages.review_helper_script_tag(
                    parent,
                    similar_token=_view_similar_token(ctx, number),
                    share_id=str(ctx.artifact["share_id"]),
                    version=number,
                )
            ).encode("utf-8")
            + _view_frame_tail(ctx, parent)
        )
        if _viewer_reads_as_self(ctx):
            presence_tag = _presence_tail(ctx, number, allow_code=True)
            tail += _measured_tail(ctx, request, number) + presence_tag
            _record_read(ctx, number, source="page")
        body = _chain(body, tail)
    grant_tail = None
    if mode == "preview":
        grant_tail = _preview_data_tail(ctx, number)
    elif mode == "render":
        grant_tail = _render_data_tail(ctx, number, version)
    if grant_tail:
        body = _chain(body, grant_tail)
    response = StreamingResponse(_bounded(body), media_type="text/html; charset=utf-8")
    apply_content_headers(
        response,
        asset_origin=asset_origin_for(request),
        assets=assets_source_for(request),
        google_frames=plan.google_frames,
    )
    apply_embed_headers(
        response,
        csp=embed_csp(
            asset_origin_for(request),
            parent,
            ask=mode in ("ask", "view") or bool(grant_tail),
            assets=assets_source_for(request),
            google_frames=plan.google_frames,
            presence=bool(presence_tag),
        ),
        parent_origin=parent,
    )
    return response


def _view_frame_tail(ctx: ReaderContext, parent: str) -> bytes:
    if not parent:
        return b""
    bridge = "\n" + pages.view_bridge_script_tag(parent, _host_origin())
    return _present_tail(ctx, entry="parent") + bridge.encode("utf-8")


def _forms_only_tail(ctx: ReaderContext, number: int, *, draft_load: str = "") -> bytes | None:
    if not ctx.artifact.get("form_responses"):
        return None
    tag = pages.live_data_script_tag(
        str(ctx.artifact["share_id"]), "", form_responses=True, version=int(number), draft_load=draft_load
    )
    return ("\n" + tag).encode("utf-8")


def _resume_draft_version(ctx: ReaderContext, draft_reader: str, head: int) -> int | None:
    from src.artifacts import reader_drafts

    if not reader_drafts.available():
        return None
    kind, _sep, reader_id = draft_reader.partition(":")
    try:
        return reader_drafts.resume_version(ctx.artifact_id, reader_drafts.Reader(kind=kind, id=reader_id), head)
    except Exception:
        log.warning("reader drafts: could not look up the version to resume for %s", ctx.artifact_id, exc_info=True)
        return None


def _reader_identity(ctx: ReaderContext) -> str:
    if ctx.guest is not None:
        return "g:" + str(ctx.guest.guest_id)
    actor = (ctx.actor or {}).get("id")
    return "u:" + str(actor) if actor else ""


def _draft_reader(ctx: ReaderContext) -> str:
    from src.artifacts.guests import guests_enabled

    if not ctx.artifact.get("form_responses") or not guests_enabled():
        return ""
    return _reader_identity(ctx)


def _is_space_home(ctx: ReaderContext) -> bool:
    if not space_reader_enabled():
        return False
    from src.repositories import artifact_spaces_repo

    return artifact_spaces_repo().get(ctx.artifact_id) is not None


def _view_similar_token(ctx: ReaderContext, number: int) -> str | None:
    from app.artifacts import similar

    if not _viewer_reads_as_self(ctx) or "nearby" in (ctx.artifact.get("reader_menu_hidden") or []):
        return None
    token = similar.token_for(ctx, None, number)
    if token is None or _is_space_home(ctx):
        return None
    return token


def _viewer_reads_as_self(ctx: ReaderContext) -> bool:
    binding = ctx.binding or {}
    actor = (ctx.actor or {}).get("id")
    return not ctx.read_only and bool(actor) and str(binding.get("cadm") or "") == str(actor)


def _measured_tail(ctx: ReaderContext, request: Request, version_number: int, *, page_id: str | None = None) -> bytes:
    notice = b""
    if ctx.artifact.get("readership_enabled"):
        notice = ("\n" + pages.read_notice_script_tag(named=_measured_by_name(ctx))).encode("utf-8")
    return notice + _engagement_tail(ctx, request, version_number, page_id=page_id)


def _readable_stream(artifact_id: str, number: int, version: dict) -> Iterator[bytes] | None:
    try:
        chunks = iter(_service().read_html(artifact_id, number, version=version))
        first = next(chunks)
    except (KeyError, StopIteration):
        return None
    return itertools.chain([first], chunks)


@router.get("/p/{share_id}/pages/{page_id}/v/{number}/embed", dependencies=[Depends(_require_host_scope)])
@_content_route
def page_version_embed(
    request: Request,
    share_id: str,
    page_id: str,
    number: int,
    c: str = "",
    vs: str = "",
    inert: str = "",
    view: str = "",
    scheme: str = "",
) -> Response:
    """One version of one Page as a preview the MAIN Agnes origin may frame.

    The Page sibling of :func:`version_embed`, for the viewer's reading and
    version compare on a Page (``vs`` adds the changed blocks against another
    live version of the same Page; marked media keep their framed player):
    same headers (``frame-ancestors`` naming the main
    origin, no menu, no live-data token, ``connect-src 'none'``), not
    recorded as a read, and ``?c=<code>`` redeems a one-time code minted with
    ``page_id`` (``POST /api/artifacts/{id}/embed-codes``). A code is bound to
    its Page: a plain version code opens no Page and a Page code opens no
    other Page and no plain version. ``number`` is the Page's own version.
    The home Page is the artifact itself and lives at :func:`version_embed`;
    a moved Page id answers ``404`` here rather than redirecting, since the
    code was minted for the id the caller holds.

    ``?view=1`` with a Page code minted for ``purpose="view"`` is the
    viewer's reading canvas on a Page: ``review-helper.js`` bound to the main
    origin (links open outside the frame, passage comments work) and
    ``connect-src`` naming the reader host. When the code is the reader's own,
    the open is recorded as a read of the artifact, exactly as the reading
    page records it, and the load is measured against this Page and its
    version. A Page carries no live-data token here, as on the reading page.
    """
    mode = "embed"
    if c:
        redeemed = _embed_code_context(request, share_id, number, c, view=view == "1", page_id=page_id)
        if isinstance(redeemed, str):
            return _embed_gate_response(request, share_id, redeemed)
        ctx, mode = redeemed
    else:
        ctx = resolve_reader_context(request, share_id, need="read")
    ref = resolve_page(ctx.artifact_id, page_id)
    if ref.is_home or ref.canonical_id != page_id:
        raise NotFound("Page not found")
    _, row = _reader_page(ctx, page_id, number)
    page_number = int(row["number"])
    parent = main_origin()
    reading = mode == "view" and _viewer_reads_as_self(ctx)
    body = _delivered(
        _linked(_page_stream(ctx, row, record=reading), ctx.artifact, row.get("source_type", "markdown")),
        ctx,
        page_number,
        page_id,
    )
    pin = (pages.preview_scheme_script_tag(scheme) + "\n").encode("utf-8") if scheme in pages.PREVIEW_SCHEMES else b""
    if mode == "view":
        body = _with_head_snippet(body, pin + _document_scripts(), paper=True)
    elif pin:
        body = _with_head_snippet(body, pin)
    diff_tail = _page_embed_diff_tail(ctx, page_id, row, vs)
    if diff_tail:
        body = _chain(body, diff_tail)
    plan = _embed_plan(request, ctx.artifact, mode=embed_support.FRAMED, parent_origin=parent, inert=inert == "1")
    if plan.tail:
        body = _chain(body, plan.tail)
    presence_tag = b""
    if mode == "view":
        helper = "\n" + pages.review_helper_script_tag(parent, page_id=ref.canonical_id)
        tail = helper.encode("utf-8") + _view_frame_tail(ctx, parent)
        if reading:
            presence_tag = _presence_tail(ctx, page_number, page_id=ref.canonical_id, allow_code=True)
            tail += _measured_tail(ctx, request, page_number, page_id=ref.canonical_id) + presence_tag
        body = _chain(body, tail)
    response = StreamingResponse(_bounded(body), media_type="text/html; charset=utf-8")
    apply_content_headers(
        response,
        asset_origin=asset_origin_for(request),
        assets=assets_source_for(request),
        google_frames=plan.google_frames,
    )
    apply_embed_headers(
        response,
        csp=embed_csp(
            asset_origin_for(request),
            parent,
            ask=mode != "embed",
            assets=assets_source_for(request),
            google_frames=plan.google_frames,
            presence=bool(presence_tag),
        ),
        parent_origin=parent,
    )
    return response


@router.get("/_embed/play", dependencies=[Depends(_require_host_scope)])
def embed_player(request: Request) -> Response:
    from src.artifacts import embeds

    if not embed_support.embeds_enabled():
        raise NotFound("not found")
    ref = embeds.parse_player_query(request.query_params.multi_items())
    if ref is None:
        raise NotFound("not found")
    provider = embeds.PROVIDERS[ref.provider]
    response = HTMLResponse(pages.embed_player_page(ref))
    apply_player_headers(response, player_origins=provider.frame_origins, parent_origin=main_origin())
    return response


@router.get("/w/{working_copy_id}/preview", dependencies=[Depends(_require_host_scope)])
@_content_route
def working_copy_preview(request: Request, working_copy_id: str, c: str = "") -> Response:
    from src.artifacts import page_links
    from src.artifacts.page_design import render_page
    from src.artifacts.working_copies import page_title, subpage_title
    from src.repositories import artifact_pages_repo, artifacts_repo

    ticket = _preview_ticket(c, working_copy_id)
    if ticket is None:
        raise NotFound("no such preview")
    if ticket[0].get("kind") == "html":
        return _html_working_copy_preview(request, working_copy_id, ticket)
    if ticket[0].get("kind") == "markdown":
        return _markdown_working_copy_preview(request, working_copy_id, ticket)
    row = _preview_code_row(ticket, working_copy_id)
    if row is None:
        raise NotFound("no such preview")
    parent = main_origin()
    title = row["title"] or ""
    artifact = None
    if row["artifact_id"] is not None:
        artifact = artifacts_repo().get(row["artifact_id"])
        if artifact is not None and row.get("page_id") is not None:
            page = artifact_pages_repo().get(row["artifact_id"], row["page_id"])
            title = subpage_title(row["markdown"], title, page["title"] if page else "")
        elif artifact is not None:
            title = page_title(row["markdown"], title, artifact["title"]) or ""
    svc = _service()
    built = render_page(
        row["markdown"],
        title or None,
        design_systems=svc.design_systems,
        store=svc.store,
        web_editor=True,
        media=None,
    )
    svc.check_built_sizes(built, row["markdown"].encode("utf-8"))
    built_html = page_links.rewrite_text(built.html, page_links.resolver_for(artifact, svc))
    plan = _embed_plan(request, artifact, mode=embed_support.FRAMED, parent_origin=parent)
    page = (
        built_html
        + "\n"
        + pages.present_script_tag(str(row["id"]), presentation="available")
        + plan.tail.decode("utf-8")
    )
    response = Response(content=page, media_type="text/html; charset=utf-8")
    apply_content_headers(response, asset_origin=asset_origin_for(request), google_frames=plan.google_frames)
    apply_embed_headers(
        response,
        csp=embed_csp(asset_origin_for(request), parent, ask=False, google_frames=plan.google_frames),
        parent_origin=parent,
    )
    return response


def _preview_ticket(code: str, working_copy_id: str) -> tuple[dict, dict] | None:
    from app.artifacts.reader_auth import code_binding_user
    from app.coordination.factory import coordination
    from src.artifacts.html_working_copies import enabled as html_enabled
    from src.artifacts.secrets import preview_code_key
    from src.artifacts.working_copies import switch_on

    if not code or len(code) > 256:
        return None
    raw = coordination().kv_delete(preview_code_key(code))
    if not raw:
        return None
    try:
        ticket = json.loads(raw)
        int(ticket.get("revision"))
    except (AttributeError, TypeError, ValueError):
        return None
    is_html = ticket.get("kind") == "html"
    is_markdown = ticket.get("kind") == "markdown"
    if (
        not (html_enabled() if is_html else (html_enabled() and switch_on()) if is_markdown else switch_on())
        or str(ticket.get("host") or "") != _host()
        or str(ticket.get("parent") or "") != main_origin()
        or str(ticket.get("working_copy_id") or "") != working_copy_id
        or not ticket.get("user_id")
    ):
        return None
    user = code_binding_user(ticket.get("binding"), str(ticket["user_id"]))
    if user is None:
        return None
    return ticket, user


def _html_working_copy_preview(request: Request, working_copy_id: str, redeemed: tuple[dict, dict]) -> Response:
    from src.artifacts.errors import ArtifactError
    from src.artifacts.html_working_copies import HtmlWorkingCopies
    from src.repositories import artifact_html_working_copies_repo, artifacts_repo

    ticket, user = redeemed
    revision = int(ticket["revision"])
    vs = ticket.get("vs_revision")
    vs = int(vs) if vs is not None else None
    try:
        copy = HtmlWorkingCopies(_service()).preview_source(user, working_copy_id, revision, vs)
    except ArtifactError:
        raise NotFound("no such preview") from None
    repo = artifact_html_working_copies_repo()
    after = repo.revision(copy["id"], revision)
    before = repo.revision(copy["id"], vs) if vs is not None else None
    if after is None or (vs is not None and before is None):
        raise NotFound("no such preview")
    parent = main_origin()
    plan = _embed_plan(
        request, artifacts_repo().get(copy["artifact_id"]), mode=embed_support.FRAMED, parent_origin=parent
    )
    page = b"".join(_with_head_snippet(iter([after["html"].encode("utf-8")]), b"", paper=True)).decode("utf-8")
    if before is not None:
        page += _diff_island(after["html"], before["html"], revision > (vs or 0), inline=True).decode("utf-8")
    page += plan.tail.decode("utf-8") + "\n" + pages.review_helper_script_tag(parent)
    response = Response(content=page, media_type="text/html; charset=utf-8")
    apply_content_headers(response, asset_origin=asset_origin_for(request), google_frames=plan.google_frames)
    apply_embed_headers(
        response,
        csp=embed_csp(asset_origin_for(request), parent, ask=False, google_frames=plan.google_frames),
        parent_origin=parent,
    )
    return response


def _markdown_working_copy_preview(request: Request, working_copy_id: str, redeemed: tuple[dict, dict]) -> Response:
    from src.artifacts import page_links
    from src.artifacts.errors import ArtifactError
    from src.artifacts.markdown_agnes_edits import MarkdownAgnesEdits
    from src.artifacts.page_design import render_page
    from src.artifacts.working_copies import page_title
    from src.repositories import artifacts_repo

    ticket, user = redeemed
    revision = int(ticket["revision"])
    vs = ticket.get("vs_revision")
    vs = int(vs) if vs is not None else None
    svc = _service()
    edits = MarkdownAgnesEdits(svc)
    try:
        copy = edits.preview_source(user, working_copy_id, revision, vs)
    except ArtifactError:
        raise NotFound("no such preview") from None
    artifact = artifacts_repo().get(copy["artifact_id"])
    after = edits.markdown_at(copy, revision)
    before = edits.markdown_at(copy, vs) if vs is not None else None
    if artifact is None or after is None or (vs is not None and before is None):
        raise NotFound("no such preview")
    title = page_title(after, copy["title"] or "", artifact["title"]) or ""

    def build(markdown: str) -> str:
        built = render_page(
            markdown, title or None, design_systems=svc.design_systems, store=svc.store, web_editor=True, media=None
        )
        svc.check_built_sizes(built, markdown.encode("utf-8"))
        return built.html

    parent = main_origin()
    after_html = page_links.rewrite_text(build(after), page_links.resolver_for(artifact, svc))
    plan = _embed_plan(request, artifact, mode=embed_support.FRAMED, parent_origin=parent)
    page = b"".join(_with_head_snippet(iter([after_html.encode("utf-8")]), b"", paper=True)).decode("utf-8")
    if before is not None:
        before_html = page_links.rewrite_text(build(before), page_links.resolver_for(artifact, svc))
        page += _diff_island(after_html, before_html, revision > (vs or 0), inline=True).decode("utf-8")
    page += (
        "\n"
        + pages.present_script_tag(str(copy["id"]), presentation="available")
        + plan.tail.decode("utf-8")
        + "\n"
        + pages.review_helper_script_tag(parent)
    )
    response = Response(content=page, media_type="text/html; charset=utf-8")
    apply_content_headers(response, asset_origin=asset_origin_for(request), google_frames=plan.google_frames)
    apply_embed_headers(
        response,
        csp=embed_csp(asset_origin_for(request), parent, ask=False, google_frames=plan.google_frames),
        parent_origin=parent,
    )
    return response


def _preview_code_row(redeemed: tuple[dict, dict], working_copy_id: str) -> dict | None:
    from app.artifacts.access import effective_level
    from src.repositories import artifact_working_copies_repo, artifacts_repo

    ticket, user = redeemed
    revision = int(ticket["revision"])
    row = artifact_working_copies_repo().get(working_copy_id)
    if row is None or row["owner_user_id"] != str(ticket["user_id"]) or int(row["revision"]) != revision:
        return None
    if row["artifact_id"] is not None:
        artifact = artifacts_repo().get(row["artifact_id"])
        level = effective_level(user, artifact) if artifact else None
        if artifact is None or level is None:
            return None
    if row.get("page_id") is not None or row.get("parent_working_copy_id") is not None:
        from src.artifacts.working_copies import working_copies

        try:
            working_copies().operable(user, row)
        except ArtifactError:
            return None
    return row


#: Documents above this size are previewed without a highlight: a block diff
#: of two multi-megabyte pages is not worth holding both in memory for.
_EMBED_DIFF_MAX_BYTES = 5 * 1024 * 1024


def _read_for_diff(ctx: ReaderContext, number: int) -> str | None:
    """One version's stored HTML as text, or ``None`` if too big / missing."""
    iterator = _service().read_html(ctx.artifact_id, number)
    buffered = b""
    try:
        for chunk in iterator:
            buffered += chunk
            if len(buffered) > _EMBED_DIFF_MAX_BYTES:
                return None
    except KeyError:
        return None
    finally:
        close = getattr(iterator, "close", None)
        if callable(close):
            close()
    return buffered.decode("utf-8", errors="replace")


def _embed_diff_tail(ctx: ReaderContext, number: int, vs: str) -> bytes | None:
    """The changed-blocks island + highlighter tag for a side-by-side embed.

    The other version is loaded only if it is a live version (the same rule
    as the embed itself), so ``vs`` cannot reach anything else. ``side`` is
    ``"new"`` for the later of the two versions, ``"old"`` for the earlier.
    The JSON escapes every ``<`` so author text can never close the island.
    """
    try:
        other = int(vs)
    except (TypeError, ValueError):
        return None
    if other == number or other < 1:
        return None
    try:
        _require_version_visibility(ctx, other)
    except NotFound:
        return None
    return _diff_island(_read_for_diff(ctx, number), _read_for_diff(ctx, other), number > other)


def _diff_island(this_html: str | None, other_html: str | None, newer: bool, inline: bool = False) -> bytes:
    from src.artifacts.visual_diff import changed_keys, changed_words, removed_words

    if this_html is None or other_html is None:
        return b'\n<script src="/_static/embed-diff.js"></script>'
    body: dict[str, Any] = {
        "side": "new" if newer else "old",
        "keys": changed_keys(this_html, other_html),
        "words": changed_words(this_html, other_html),
    }
    if inline:
        body["removed"] = removed_words(this_html, other_html)
    payload = json.dumps(body)
    payload = payload.replace("<", "\\u003c")
    return (
        '\n<script type="application/json" id="agnes-embed-diff">'
        + payload
        + '</script>\n<script src="/_static/embed-diff.js"></script>'
    ).encode("utf-8")


def _read_page_for_diff(ctx: ReaderContext, row: dict) -> str | None:
    buffered = b""
    try:
        for chunk in _page_stream(ctx, row, record=False):
            buffered += chunk
            if len(buffered) > _EMBED_DIFF_MAX_BYTES:
                return None
    except NotFound:
        return None
    return buffered.decode("utf-8", errors="replace")


def _page_embed_diff_tail(ctx: ReaderContext, page_id: str, row: dict, vs: str) -> bytes | None:
    try:
        other = int(vs)
    except (TypeError, ValueError):
        return None
    number = int(row["number"])
    if other == number or other < 1:
        return None
    try:
        _, other_row = _reader_page(ctx, page_id, other)
    except NotFound:
        return None
    return _diff_island(_read_page_for_diff(ctx, row), _read_page_for_diff(ctx, other_row), number > other)


def _preview_grant_context(share_id: str, number: int, token: str) -> ReaderContext | str:
    from app.render.grants import preview_binding, redeem_preview

    granted = redeem_preview(token, share_id=share_id, number=number, host=_host())
    if isinstance(granted, str):
        return granted
    return ReaderContext(
        artifact=granted.artifact,
        current_version=granted.artifact.get("head_version"),
        read_only=True,
        asset_binding=preview_binding(granted),
    )


def _preview_data_tail(ctx: ReaderContext, number: int) -> bytes | None:
    from app.render.settings import GRANT_SLACK_S, preview_settings
    from src.repositories import artifacts_repo

    pub = ctx.artifact
    binding = ctx.asset_binding or {}
    if (pub.get("data_mode") or "none") != "shared" or binding.get("sb") != "preview":
        return None
    version = artifacts_repo().get_version(str(pub["id"]), int(number)) or {}
    ttl = preview_settings().timeout_seconds + GRANT_SLACK_S
    token = mint_data_token(
        pub,
        user_id=None,
        version_number=int(number),
        queries_hash=version.get("queries_hash"),
        ttl_s=ttl,
        read_only=True,
        binding=dict(binding),
    )
    tag = pages.live_data_script_tag(str(pub["share_id"]), token, ttl_s=ttl, version=int(number))
    return ("\n" + tag).encode("utf-8")


def _render_data_tail(ctx: ReaderContext, number: int, version: dict | None) -> bytes | None:
    from app.render.settings import GRANT_SLACK_S, settings

    pub = ctx.artifact
    binding = ctx.asset_binding or {}
    job_id = str(binding.get("job") or "")
    if binding.get("sb") != "render" or not job_id or (pub.get("data_mode") or "none") == "none":
        return None
    if ctx.actor is None or not ctx.actor.get("id"):
        return None
    from app.render.grants import binding_authority

    if binding_authority(job_id, str(ctx.actor["id"]), pub) is None:
        return None
    data_number = reader_version(pub)
    head = version if (version or {}).get("number") == data_number else _version_for_token(ctx, data_number)
    ttl = settings().timeout_seconds + GRANT_SLACK_S
    token = mint_data_token(
        pub,
        user_id=str(ctx.actor["id"]),
        version_number=int(number),
        queries_hash=(head or {}).get("queries_hash"),
        ttl_s=ttl,
        read_only=True,
        binding={"sb": "render", "job": job_id},
    )
    tag = pages.live_data_script_tag(str(pub["share_id"]), token, ttl_s=ttl, version=int(number))
    return ("\n" + tag).encode("utf-8")


def _render_grant_context(share_id: str, number: int, token: str) -> ReaderContext | str:
    from app.artifacts.access import human_id
    from app.render.grants import is_preview_token, redeem

    if is_preview_token(token):
        return _preview_grant_context(share_id, number, token)
    granted = redeem(token, share_id=share_id, number=number, host=_host())
    if isinstance(granted, str):
        return granted
    return ReaderContext(
        artifact=as_seen_at(granted.artifact, granted.level),
        current_version=granted.artifact.get("head_version"),
        actor={"id": human_id(granted.user), "level": granted.level},
        level=granted.level,
        read_only=True,
        asset_binding={"sb": "render", "job": granted.job_id},
    )


def _embed_code_context(
    request: Request,
    share_id: str,
    number: int,
    code: str,
    *,
    ask: bool = False,
    view: bool = False,
    page_id: str | None = None,
) -> tuple[ReaderContext, str] | str:
    """Redeem a one-time embed code into a read-only :class:`ReaderContext`,
    plus the mode the response renders in: ``"ask"``, ``"view"`` or ``"embed"``.

    The code is consumed first (``kv_delete`` is get-and-delete), so a
    mismatched attempt spends it too. Nothing about the code is logged and no
    cookie is set: the preview is authorised for this one response only.

    A password-protected artifact still needs its unlock cookie (or manage
    level) — the code proves who is asking, not that they know the password.

    Ask mode is ``ask`` (the URL said so) AND the code's own ``purpose`` is
    ``"ask"`` (the main origin minted it for the companion page). Only then
    does the context carry what :func:`_data_tail` needs to mint a data
    token — a ``code`` binding (:func:`app.artifacts.reader_auth._binding_holds`)
    made of the code's issue time, governing admin and originating
    credential, and the user row — so a plain-embed context stays exactly
    what it was: no binding, no user, no token.
    """
    from app.artifacts.access import at_least, human_id
    from app.artifacts.reader_auth import _password_satisfied, reader_level
    from app.coordination.factory import coordination
    from src.artifacts.secrets import embed_code_key
    from src.repositories import artifacts_repo

    refused = "sign_in"
    raw = coordination().kv_delete(embed_code_key(code))
    if not raw:
        return refused
    try:
        ticket = json.loads(raw)
        bound_number = int(ticket.get("number"))
    except (AttributeError, TypeError, ValueError):
        return refused
    if (
        str(ticket.get("host") or "") != _host()
        or str(ticket.get("share_id") or "") != share_id
        or bound_number != int(number)
        or (ticket.get("page_id") or None) != page_id
        or not ticket.get("user_id")
    ):
        return refused
    artifact = artifacts_repo().get_by_share_id(share_id)
    if (
        artifact is None
        or artifact.get("status") == "trashed"
        or str(artifact.get("id")) != str(ticket.get("artifact_id") or "")
    ):
        return refused
    from app.artifacts.reader_auth import code_binding_user

    # Account state, the minting credential and the view-as epoch, all as of
    # NOW against the code's own issue time: a code minted before a logout,
    # a deactivation or a view-as change opens nothing after it.
    binding = ticket.get("binding")
    user = code_binding_user(binding, str(ticket["user_id"]))
    if user is None:
        return refused
    level = reader_level(user, artifact)
    if level is None:
        return "no_access"
    if password_active(artifact) and not at_least(level, "manage") and not _password_satisfied(request, artifact):
        return "password"
    # Ask mode needs the gate to hold NOW, not only when the code was
    # minted: a code lives 120 s, and the instance switch turned off in
    # between renders the plain preview — no data tail, no selection helper
    # — exactly as a non-ask request. The artifact's own chat opt-in is NOT
    # a gate here (the mint's `_ask_embed_allowed`, #2983 PM decision 2): a
    # reader who can read the artifact may dock it live beside a
    # conversation; the level re-checked above is what bounds them.
    from app.instance_config import artifact_chat_enabled
    from app.switches import switch_value

    purpose = ticket.get("purpose")
    if bool(ask) and purpose == "ask" and artifact_chat_enabled():
        mode = "ask"
    elif bool(view) and purpose == "view" and switch_value("artifact_viewer"):
        mode = "view"
    else:
        mode = "embed"
    # The code's own binding, re-keyed for the data token: `code_binding_user`
    # has just verified it, and `_binding_holds` re-runs the same rule on
    # every data call.
    code_binding = {
        "sb": "code",
        "cms": int(binding.get("issued_ms") or 0),
        "cadm": str(binding.get("admin") or ""),
        "org": dict(binding["origin"]),
        "pur": mode,
    }
    if mode == "embed":
        return ReaderContext(
            artifact=as_seen_at(artifact, level),
            current_version=artifact.get("head_version"),
            actor={"id": human_id(user), "level": level},
            level=level,
            read_only=True,
            asset_binding=code_binding,
        ), "embed"
    from app.artifacts.reader_auth import interactive_origin

    reads_as_self = code_binding["cadm"] == str(human_id(user) or "") and interactive_origin(code_binding["org"])
    return (
        ReaderContext(
            artifact=as_seen_at(artifact, level),
            current_version=artifact.get("head_version"),
            actor={"id": human_id(user), "level": level},
            level=level,
            read_only=not (mode == "view" and reads_as_self),
            binding=code_binding,
            user=user,
        ),
        mode,
    )


def _require_version_visibility(ctx: ReaderContext, number: int) -> dict:
    """The version, when it is live — anything else (a reserved row still
    uploading, a number that never existed) answers ``404``."""
    from src.repositories import artifacts_repo

    version = artifacts_repo().get_version(ctx.artifact_id, number)
    if version is None or version["state"] != "live" or not _brain_version_readable(ctx, number):
        raise NotFound(f"no such version: v{number}")
    return version


def _brain_version_readable(ctx: ReaderContext, number: int) -> bool:
    from src.brain_pages.access import version_shown

    return version_shown(ctx.user, ctx.artifact, number)


def _brain_readable_rows(ctx: ReaderContext, rows: list[dict]) -> list[dict]:
    from app.auth.system_users import is_brain_artifact
    from src.brain_pages.access import readable_versions

    if not is_brain_artifact(ctx.artifact):
        return rows
    kept = readable_versions(ctx.user, ctx.artifact_id, [int(r["number"]) for r in rows])
    return [r for r in rows if int(r["number"]) in kept]


@router.get("/p/{share_id}/review/frame", dependencies=[Depends(_require_host_scope)])
@_content_route
def review_frame(request: Request, v: int | None = None, vs: str = "", ctx: ReaderContext = _READ) -> Response:
    """The document under review, in the one embeddable content response.

    ``FRAME_CSP`` (``frame-ancestors 'self'``) instead of ``'none'``, and one
    appended ``review-helper.js`` whose ``data-origin`` names this host — so
    the selections it posts can only reach a parent on the artifacts host,
    not an attacker's page that managed to embed the frame.

    ``?vs=<n>`` is the visual diff's side-by-side mode, with the same meaning
    and the same leniency as on :func:`version_embed`: the changed blocks are
    highlighted and the frame reports and follows its scroll position, so the
    two panes scroll together.
    """
    number = v if v is not None else ctx.artifact.get("head_version")
    if number is None:
        raise NotFound("this artifact has no live version")
    _require_version_visibility(ctx, int(number))
    tag = (
        '\n<script src="/_static/review-helper.js" data-origin="'
        + html_mod.escape(_host_origin(), quote=True)
        + '"></script>'
    )
    stream = _delivered(
        _linked(_open_document(ctx, int(number), source="review"), ctx.artifact, _version_source(ctx, int(number))),
        ctx,
        int(number),
    )
    diff_tail = _embed_diff_tail(ctx, int(number), vs) if vs else None
    forms_tail = b""
    if ctx.artifact.get("form_responses"):
        forms_tail = (
            "\n"
            + pages.live_data_script_tag(str(ctx.artifact["share_id"]), "", form_responses=True, version=int(number))
        ).encode("utf-8")
    return _document_response(
        stream,
        request=request,
        tail=tag.encode("utf-8") + (diff_tail or b"") + _status_tail(ctx, int(number)) + forms_tail,
        frame=True,
        head=_ai_snippet(ctx, int(number)),
        embeds=_embed_plan(request, ctx.artifact, mode=embed_support.FRAMED, parent_origin=_host_origin()),
    )


@router.get("/p/{share_id}/source", dependencies=[Depends(_require_host_scope)])
def source(v: int | None = None, ctx: ReaderContext = _READ) -> Response:
    """The retained source. Text, not a document: served as ``text/markdown``
    (or escaped HTML) so a browser shows it rather than rendering it — which
    is why this route is NOT a content route."""
    if v is not None:
        # ``?v=N`` must name a live version.
        _require_version_visibility(ctx, v)
    result = _service().read_source(ctx.artifact_id, v if v is not None else ctx.artifact.get("head_version"))
    if result is None:
        raise NotFound("this version has no retained source")
    content_type, body = result
    if content_type.startswith("text/html"):
        # Author HTML as TEXT: escaped, and labelled text/plain, so nothing
        # here can execute in Agnes's own origin.
        body = html_mod.escape(body)
        content_type = "text/plain; charset=utf-8"
    response = PlainTextResponse(body, media_type=content_type)
    apply_chrome_headers(response)
    # Markdown carries no comment (a saved export is re-uploaded as the next
    # version, and an injected note would ride along); the Link header is
    # the channel that leaves the bytes alone.
    response.headers["link"] = DESCRIBED_BY_LINK
    return response


@router.get("/p/{share_id}/export/markdown", dependencies=[Depends(_require_host_scope)])
def export_markdown(request: Request, v: int | None = None, ctx: ReaderContext = _READ) -> Response:
    """The document as Markdown — the author's own verbatim when retained.

    The export counter is charged per artifact per CLIENT, and the client
    key is derived here (the service cannot know who "the client" is): the
    signed-in user or the trusted client IP.
    """
    from app.auth.client_ip import trusted_client_ip

    if v is not None:
        # Same rule as ``/source``: only a live version.
        _require_version_visibility(ctx, v)
    actor = ctx.actor or {}
    client_key = str(actor.get("id") or trusted_client_ip(request) or "anonymous")
    number = v if v is not None else ctx.artifact.get("head_version")
    filename, content_type, body, kind = _service().export_markdown(ctx.artifact_id, number, client_key=client_key)
    if kind == "original":
        from src.artifacts import page_links

        body = page_links.rewrite_for_reader(body, ctx.artifact, _service())
    response = PlainTextResponse(body, media_type=content_type)
    response.headers["content-disposition"] = f'attachment; filename="{filename}"'
    response.headers["x-artifact-markdown-source"] = kind
    apply_chrome_headers(response)
    response.headers["link"] = DESCRIBED_BY_LINK
    return response


# ---------------------------------------------------------------------------
# metadata
# ---------------------------------------------------------------------------


@router.get("/p/{share_id}/meta", dependencies=[Depends(_require_host_scope)])
def meta(ctx: ReaderContext = _META) -> Response:
    """Metadata, readable while password-locked (spec §8).

    ``need="meta"``: a reader who hit the unlock form needs to be able to see
    WHAT they are locked out of, and the review page needs ``protected`` to
    know a refusal was the password rather than the grant.
    """
    response = JSONResponse(_meta_payload(ctx))
    apply_chrome_headers(response)
    return response


@router.get("/p/{share_id}/live", dependencies=[Depends(_require_host_scope)])
def live(ctx: ReaderContext = _META) -> Response:
    """The polling pointer: only the fields that mean "something changed".

    Kept explicit so a field added later cannot silently start triggering
    every open review page's refresh.
    """
    from src.repositories import artifacts_repo

    versions = artifacts_repo().list_versions(ctx.artifact_id)
    visible = _visible_threads(ctx)
    payload = {
        "head_version": ctx.artifact.get("head_version"),
        "updated_at": str(ctx.artifact.get("updated_at") or ""),
        "versions_count": len(versions),
        "comment_threads": len(visible),
        "comment_replies": sum(len(thread.get("replies") or []) for thread in visible),
        "status": lifecycle.visible_status(ctx.artifact["status"]),
    }
    response = JSONResponse(payload)
    apply_chrome_headers(response)
    return response


@router.get("/p/{share_id}/head", dependencies=[Depends(_require_host_scope)])
def watched_head(request: Request, share_id: str) -> Response:
    """The head version a reading page's watch token may read now: ``{head_version}``.

    Called by ``version-watch.js`` from inside the sandboxed document, so the
    purpose-only watch token in ``Authorization`` is the whole authority and
    no cookie is read. Every access rule the page render took is taken again
    on each call; a refused token answers ``403`` and the page stops asking.
    """
    from app.auth.rate_limit import _client_ip_key

    if not _under_limit(version_watch.CHECK_RATE_LIMIT, "artifact-version-watch", _client_ip_key(request), share_id):
        return _data_json({"error": "rate_limited"}, 429)
    return _data_json({"head_version": version_watch.head_for(request, share_id)})


@router.get("/p/{share_id}/versions", dependencies=[Depends(_require_host_scope)])
@_keeps_stay
def versions(request: Request, format: str = "json", ctx: ReaderContext = _READ) -> Response:
    """The version list, as JSON or as the picker page (``?format=html``)."""
    if format == "html":
        forward = _viewer_forward(request, ctx, viewer_links.Place(section="pd-versions"))
        if forward is not None:
            return forward
    from app.artifacts.access import at_least
    from src.repositories import artifacts_repo

    rows = _brain_readable_rows(ctx, artifacts_repo().list_versions(ctx.artifact_id))
    head = ctx.current_version if ctx.current_version is not None else ctx.artifact.get("head_version")
    names = _author_names(ctx.artifact_id, rows, signed_in=ctx.actor is not None)
    by_number = {r["number"]: r for r in rows}
    payload = [_version_payload(row, head, names=names, by_number=by_number) for row in rows]

    response: Response
    if format == "html":
        response = HTMLResponse(
            pages.versions_page(
                ctx.share_id,
                str(ctx.artifact["title"]),
                payload,
                head,
                protected=password_active(ctx.artifact),
                base_url=_host_origin(),
            )
        )
    else:
        response = JSONResponse(
            {
                "share_id": ctx.share_id,
                "head_version": head,
                "reader_version": reader_version_if_behind({**ctx.artifact, "head_version": head}),
                "head_mode": ctx.artifact["head_mode"],
                "status": lifecycle.visible_status(ctx.artifact["status"]),
                # Only an Editor publishes; everyone else comments.
                "may_publish": ctx.actor is not None and at_least(ctx.level, "manage"),
                "versions": payload,
            }
        )
    apply_chrome_headers(response)
    return response


@router.get("/p/{share_id}/diff/{spec}", dependencies=[Depends(_require_host_scope)])
def diff(spec: str, format: str = "unified", ctx: ReaderContext = _READ) -> Response:
    """``{a}..{b}`` in ``unified`` | ``json`` | ``html`` | ``visual``.

    ``visual`` is Agnes's own page embedding the two sandboxed frames; the
    other three come straight from the ported diff engine.
    """
    match = _DIFF_RE.match(spec)
    if not match:
        raise ArtifactError("invalid_diff_spec", 400, "the diff spec must look like 3..5")
    a, b = int(match.group("a")), int(match.group("b"))
    _require_version_visibility(ctx, a)
    _require_version_visibility(ctx, b)

    response: Response
    if format == "visual":
        from src.repositories import artifacts_repo

        repo = artifacts_repo()
        older = repo.get_version(ctx.artifact_id, a) or {}
        newer = repo.get_version(ctx.artifact_id, b) or {}
        response = HTMLResponse(
            pages.visual_diff_page(
                ctx.share_id,
                a,
                b,
                older_title=str(older.get("title") or ""),
                newer_title=str(newer.get("title") or ""),
            )
        )
        apply_chrome_headers(response)
        return response

    content_type, body = _service().diff(ctx.artifact_id, a, b, format)
    if content_type.startswith("application/json"):
        response = Response(content=body, media_type=content_type)
    else:
        response = PlainTextResponse(body, media_type=content_type)
    apply_chrome_headers(response)
    return response


# ---------------------------------------------------------------------------
# review page
# ---------------------------------------------------------------------------


@router.get("/p/{share_id}/signin", dependencies=[Depends(_require_host_scope)])
def reader_sign_in(request: Request, page: str = "", ctx: ReaderContext = _READ) -> Response:
    from app.artifacts.access import effective_level
    from app.artifacts.reader_auth import sign_in_challenge
    from app.instance_config import get_artifact_viewer_enabled

    if not get_artifact_viewer_enabled():
        raise NotFound("not found")
    if ctx.actor is None:
        raise sign_in_challenge(ctx.share_id)
    page_id = page if page and viewer_links.valid_id(page) else None
    lang = viewer_links.lang_from(request.query_params)
    target = viewer_links.with_lang(_page_path(ctx, page_id) if page_id else "/p/" + quote(ctx.share_id, safe=""), lang)
    origin = main_origin()
    if origin and ctx.user is not None and effective_level(ctx.user, ctx.artifact):
        target = viewer_links.viewer_url(
            origin,
            str(ctx.artifact["id"]),
            viewer_links.Place(page_id=page_id, lang=lang),
            full_page=_opens_full_page(ctx.artifact),
        )
    response = RedirectResponse(target, status_code=302)
    apply_chrome_headers(response)
    response.headers["cache-control"] = "no-store"
    return response


@router.get("/p/{share_id}/guest/frame", dependencies=[Depends(_require_host_scope)])
@_content_route
def guest_frame(
    request: Request,
    v: int | None = None,
    page: str = "",
    page_version: int | None = None,
    latest: int = 0,
    dl: str = "",
    ctx: ReaderContext = _READ,
) -> Response:
    from app.instance_config import get_artifact_viewer_enabled

    if not get_artifact_viewer_enabled() and ctx.guest is None:
        raise NotFound("not found")
    pub = ctx.artifact
    notice = pages.read_notice_script_tag(named=_measured_by_name(ctx)) if pub.get("readership_enabled") else ""
    helper = ("\n" + pages.guest_frame_script_tag() + ("\n" + notice if notice else "")).encode("utf-8")
    plan = _embed_plan(request, pub, mode=embed_support.FRAMED, parent_origin=_host_origin())
    if page and viewer_links.valid_id(page):
        ref = resolve_page(ctx.artifact_id, page)
        if not ref.is_home:
            _page, row = _reader_page(ctx, ref.canonical_id, page_version)
            page_number = int(row["number"])
            stream = _delivered(
                _linked(_page_stream(ctx, row, source="page"), pub, row.get("source_type", "markdown")),
                ctx,
                page_number,
                ref.canonical_id,
            )
            tail = (
                (_present_tail(ctx) or b"")
                + _engagement_tail(ctx, request, page_number, page_id=ref.canonical_id)
                + helper
            )
            return _document_response(
                stream, request=request, tail=tail, frame=True, head=_document_scripts(), embeds=plan
            )
    head = pub.get("head_version")
    number = v if v is not None else head
    if number is None:
        raise NotFound("this artifact has no live version")
    _require_version_visibility(ctx, int(number))
    stream = _delivered(
        _linked(_open_document(ctx, int(number), source="page"), pub, _version_source(ctx, int(number))),
        ctx,
        int(number),
    )
    tail = (
        (_present_tail(ctx, head=v is None or latest == 1) or b"")
        + (
            _data_tail(
                ctx,
                int(number),
                screen=latest == 1 and viewer_links.screen_from(request.query_params),
                draft_load=dl,
            )
            or b""
        )
        + _engagement_tail(ctx, request, int(number))
        + helper
    )
    return _document_response(
        stream,
        request=request,
        tail=tail,
        frame=True,
        head=_document_scripts() + _ai_snippet(ctx, int(number)),
        embeds=plan,
    )


@router.get("/p/{share_id}/review", dependencies=[Depends(_require_host_scope)])
@_keeps_stay
def review(request: Request, v: int | None = None, ctx: ReaderContext = _READ) -> Response:
    """The trusted review chrome (spec §8.4). Carries no author content.

    Mints the host's ``pub_csrf`` double-submit token as well: spec §8.1 puts
    reader-host CSRF on "the review page's own forms", and a reader who
    reaches a locked document from here needs the token in hand when the
    unlock panel appears — the unlock page is not the only issuer.
    """
    number = v if v is not None else ctx.artifact.get("head_version")
    if number is not None:
        # Same visibility gate as the frame, the version page and the
        # exports: readership rows carry no version foreign key, so without
        # it a guessed or hidden ``v`` was counted (and webhooked) as a read.
        try:
            _require_version_visibility(ctx, int(number))
        except NotFound:
            if v is None:
                raise
            # A ``?v=N`` that is not live any more — a link saved while a
            # comment's ``url`` still carried ``?v=<its version>`` (#2983;
            # it now points at the head's page), or any hand-made one —
            # and an Editor may have deleted that version since (only OPEN
            # PASSAGE comments pin one). The thread is still listed on the
            # head's review page, so send the reader there;
            # browsers carry the fragment across a redirect whose Location
            # has none, so the thread stays focused. Nothing is recorded
            # for the number asked for.
            redirect = RedirectResponse(
                viewer_links.with_lang(f"/p/{ctx.share_id}/review", viewer_links.lang_from(request.query_params)),
                status_code=302,
            )
            apply_chrome_headers(redirect)
            return redirect
        forward = _viewer_forward(request, ctx, viewer_links.Place(version=v, comments=True))
        if forward is not None:
            return forward
        _record_read(ctx, int(number), source="review")
    from app.switches import switch_value

    token = mint_csrf(request)
    response = HTMLResponse(
        pages.review_page(
            ctx.share_id,
            str(ctx.artifact["title"]),
            version=v if v is not None else ctx.artifact.get("head_version"),
            comments_open=_may_comment_now(ctx),
            signed_in=ctx.actor is not None or ctx.guest is not None,
            base_url=_host_origin(),
            comment_flow=bool(switch_value("artifact_comment_flow")),
            embeds=embed_support.embeds_enabled(),
            closed_note=_closed_note(ctx),
            identity=_guest_identity_note(ctx),
            sign_out_csrf=token,
            guest_note=_member_guest_note(ctx),
            draft_reader=_reader_identity(ctx) if ctx.guest is not None else "",
            lang=viewer_links.lang_from(request.query_params),
        )
    )
    set_csrf_cookie(response, request, token)
    apply_chrome_headers(response)
    if ctx.guest is not None:
        _allow_own_form_origin(response)
    return response


def _member_guest_visibility(ctx: ReaderContext) -> str | None:
    from src.artifacts.guests import member_guest_visibility

    return member_guest_visibility(ctx.artifact, member=ctx.actor is not None and ctx.guest is None)


def _member_guest_note(ctx: ReaderContext) -> str | None:
    from src.artifacts.guests import guest_discussion_note

    return guest_discussion_note(_member_guest_visibility(ctx))


def _closed_note(ctx: ReaderContext) -> str:
    if ctx.read_only:
        return "You are viewing as another person, read-only: comments are closed."
    if ctx.guest is not None:
        return "As a guest Reader you can read this document and its comments, but not comment."
    if ctx.actor is not None:
        return "Comments are closed for you on this artifact."
    return f"Sign in to this {get_instance_brand_short()} instance to comment."


def _guest_identity_note(ctx: ReaderContext) -> str | None:
    if ctx.guest is None:
        return None
    return f"Signed in as {ctx.guest.label}. Reads and comments are recorded under this name."


def _page_comments_enabled() -> bool:
    from app.artifacts.knowledge import enabled

    return enabled() and space_reader_enabled()


def _page_review_route(
    request: Request, ctx: ReaderContext, page_id: str, number: int | None, *, frame: bool
) -> tuple[Response | None, dict, dict]:
    from app.artifacts.knowledge import enabled

    if not _page_comments_enabled():
        raise NotFound("Page not found")
    ref = resolve_page(ctx.artifact_id, page_id)
    if not frame:
        moved = _canonical_page_redirect(request, ctx, ref, page_id, number)
        if moved is not None:
            return moved, {}, {}
    if ref.is_home:
        if frame:
            raise NotFound("Page not found")
        path = "/p/" + quote(ctx.share_id, safe="") + "/review" + (f"?v={number}" if number is not None else "")
        path = viewer_links.with_lang(path, viewer_links.lang_from(request.query_params))
        redirect = RedirectResponse(path, status_code=302)
        redirect.headers["cache-control"] = "private, no-store"
        apply_chrome_headers(redirect)
        return redirect, {}, {}
    if not enabled():
        raise NotFound("Page not found")
    if frame and ref.canonical_id != page_id:
        raise NotFound("Page not found")
    page, row = _reader_page(ctx, ref.canonical_id, number)
    return None, page, row


@router.get("/p/{share_id}/pages/{page_id}/review", dependencies=[Depends(_require_host_scope)])
def reader_page_review(request: Request, page_id: str, ctx: ReaderContext = _READ) -> Response:
    return _page_review_response(request, ctx, page_id, None)


@router.get("/p/{share_id}/pages/{page_id}/v/{number}/review", dependencies=[Depends(_require_host_scope)])
def reader_page_version_review(request: Request, page_id: str, number: int, ctx: ReaderContext = _READ) -> Response:
    return _page_review_response(request, ctx, page_id, number)


def _page_review_response(request: Request, ctx: ReaderContext, page_id: str, number: int | None) -> Response:
    moved, page, row = _page_review_route(request, ctx, page_id, number, frame=False)
    if moved is not None:
        return moved
    _record_read(ctx, int(ctx.artifact["head_version"]), source="review")
    from app.switches import switch_value

    token = mint_csrf(request)
    response = HTMLResponse(
        pages.review_page(
            ctx.share_id,
            f"{page['title']} - {ctx.artifact['title']}",
            version=None,
            comments_open=_may_comment_now(ctx),
            signed_in=ctx.actor is not None or ctx.guest is not None,
            base_url=_host_origin(),
            comment_flow=bool(switch_value("artifact_comment_flow")),
            embeds=embed_support.embeds_enabled(),
            closed_note=_closed_note(ctx),
            identity=_guest_identity_note(ctx),
            sign_out_csrf=token,
            guest_note=_member_guest_note(ctx),
            draft_reader=_reader_identity(ctx) if ctx.guest is not None else "",
            page_id=str(page["id"]),
            revision=int(row["number"]),
            head_revision=int(page["head_version"]),
            lang=viewer_links.lang_from(request.query_params),
        )
    )
    set_csrf_cookie(response, request, token)
    apply_chrome_headers(response)
    response.headers["cache-control"] = "private, no-store"
    if ctx.guest is not None:
        _allow_own_form_origin(response)
    return response


@router.get("/p/{share_id}/pages/{page_id}/review/frame", dependencies=[Depends(_require_host_scope)])
@_content_route
def reader_page_review_frame(
    request: Request, page_id: str, v: int | None = None, ctx: ReaderContext = _READ
) -> Response:
    _, _, row = _page_review_route(request, ctx, page_id, v, frame=True)
    tag = (
        '\n<script src="/_static/review-helper.js" data-origin="'
        + html_mod.escape(_host_origin(), quote=True)
        + '"></script>'
    )
    stream = _delivered(
        _linked(_page_stream(ctx, row), ctx.artifact, row.get("source_type", "markdown")),
        ctx,
        int(row["number"]),
        page_id,
    )
    return _document_response(
        stream,
        request=request,
        tail=tag.encode("utf-8"),
        frame=True,
        embeds=_embed_plan(request, ctx.artifact, mode=embed_support.FRAMED, parent_origin=_host_origin()),
    )


def _respond_state(ctx: ReaderContext) -> str:
    if ctx.actor is None and ctx.guest is None:
        return "anonymous"
    if ctx.read_only:
        return "read_only"
    if not ctx.artifact.get("form_responses"):
        return "disabled"
    if not _may_comment_now(ctx):
        return "closed"
    return "ready"


def _respond_audience(ctx: ReaderContext) -> str:
    if ctx.artifact.get("comments_visible", True):
        return "everyone who can open this document"
    return "the document's authors and editors"


def _reader_display_name(ctx: ReaderContext) -> str:
    if ctx.guest is not None:
        return str(ctx.guest.label)
    user = ctx.user or {}
    return str(user.get("name") or user.get("email") or "you")


@router.get("/p/{share_id}/respond", dependencies=[Depends(_require_host_scope)])
def respond(ctx: ReaderContext = _READ) -> Response:
    """The reader's confirmation window for a form response (Agnes chrome)."""
    response = HTMLResponse(
        pages.render_respond_page(
            ctx.share_id,
            str(ctx.artifact["title"]),
            state=_respond_state(ctx),
            reader_name=_reader_display_name(ctx),
            audience=_respond_audience(ctx),
            max_bytes=int(_service().limits["form_response_max_bytes"]),
            reader=_receipt_reader(ctx),
        )
    )
    apply_chrome_headers(response)
    return response


def _receipt_reader(ctx: ReaderContext) -> str:
    from src.artifacts import reader_drafts

    if ctx.read_only or not reader_drafts.available():
        return ""
    if ctx.guest is None and (ctx.binding or {}).get("sb") != "cookie":
        return ""
    return _draft_reader(ctx)


def _live_version_or_none(ctx: ReaderContext, raw: Any) -> int | None:
    if not isinstance(raw, int) or isinstance(raw, bool):
        return None
    from src.repositories import artifacts_repo

    row = artifacts_repo().get_version(ctx.artifact_id, raw)
    if row is None or row.get("state") != "live":
        return None
    return raw


@router.post("/p/{share_id}/responses", dependencies=[Depends(_require_host_scope)])
async def create_form_response(request: Request, ctx: ReaderContext = _READ) -> Response:
    """Save the answer a reader confirmed in the respond window as a comment
    marked ``origin='form'``: ``{"body": "<markdown>", "title"?, "version"?}``."""
    from src.artifacts.errors import ArtifactError

    if ctx.actor is None and ctx.guest is None:
        raise ArtifactError(
            "sign_in_required", 403, f"sign in to this {get_instance_brand_short()} instance to send an answer"
        )
    if ctx.read_only:
        raise view_as_read_only_error()
    if not ctx.artifact.get("form_responses"):
        raise ArtifactError("form_responses_disabled", 409, "this artifact does not accept form responses")
    _require_comment_gate(ctx)
    from src.artifacts import reader_drafts, response_receipts

    body = await _json_body(request)
    raw_text, raw_title = body.get("body"), body.get("title")
    text = raw_text if isinstance(raw_text, str) else ""
    if not text.strip():
        raise ArtifactError("form_response_empty", 422, "the answer is empty")
    title = raw_title if isinstance(raw_title, str) else None
    response_receipts.storable(text, "answer")
    if title is not None:
        response_receipts.storable(title, "title")
    limit = int(_service().limits["form_response_max_bytes"])
    if len(text.encode("utf-8")) > limit:
        raise ArtifactError("form_response_too_large", 422, f"the answer is over the {limit} byte limit")
    submission = response_receipts.submission(body, text, title)
    if submission is not None:
        claimed = request.headers.get(reader_drafts.READER_HEADER)
        return await asyncio.to_thread(_form_response_with_receipt, ctx, claimed, submission, text, title)

    def _create() -> dict:
        thread = _service().create_comment(
            actor=ctx.service_actor,
            artifact_id=ctx.artifact_id,
            body=text,
            version_number=_live_version_or_none(ctx, body.get("version")),
            title=title,
            origin="form",
        )
        _audit_comment(ctx, "artifact.comment.create", thread["id"], kind=thread["kind"], origin="form")
        return thread

    thread = await asyncio.to_thread(_create)
    response = JSONResponse(
        {"id": thread["id"], "kind": thread["kind"], "version_number": thread["version_number"], "status": "open"},
        status_code=201,
    )
    apply_chrome_headers(response)
    return response


def _form_response_with_receipt(
    ctx: ReaderContext, claimed: str | None, submission: Any, text: str, title: str | None
) -> Response:
    from src.artifacts import response_receipts

    owner = _draft_owner(ctx, claimed, limited=False)

    def create(record: Callable[[Any, str], None]) -> dict:
        return _service().create_comment(
            actor=ctx.service_actor,
            artifact_id=ctx.artifact_id,
            body=text,
            version_number=submission.version,
            title=title,
            origin="form",
            page_id=submission.page or None,
            with_thread=record,
        )

    saved, created = response_receipts.save(ctx.artifact_id, owner, submission, create, guest=ctx.guest)
    thread_id = str(saved["thread_id"])
    if created:
        _audit_comment(ctx, "artifact.comment.create", thread_id, kind="document", origin="form")
    else:
        _audit_comment(ctx, "artifact.form_response.replay", thread_id, origin="form")
    response = JSONResponse(
        {
            "id": thread_id,
            "kind": "document",
            "version_number": int(saved["version_number"]),
            "status": "open",
            "ref": submission.ref,
        },
        status_code=201 if created else 200,
    )
    apply_chrome_headers(response)
    response.headers["cache-control"] = "private, no-store"
    return response


def _draft_owner(
    ctx: ReaderContext, claimed: str | None, *, limit: str = "", scope: str = "", limited: bool = True
) -> Any:
    from src.artifacts import reader_drafts
    from src.artifacts.errors import QuotaExceeded
    from src.artifacts.guests import guests_enabled

    if not guests_enabled():
        raise NotFound("not found")
    if ctx.actor is None and ctx.guest is None:
        raise ArtifactError("sign_in_required", 403, "sign in to keep answers for your account")
    if ctx.read_only:
        raise view_as_read_only_error()
    if ctx.guest is None and (ctx.binding or {}).get("sb") != "cookie":
        raise ArtifactError("browser_session_required", 403, "kept answers are only for the reader's own browser")
    if not ctx.artifact.get("form_responses"):
        raise ArtifactError("form_responses_disabled", 409, "this artifact does not accept form responses")
    _require_comment_gate(ctx)
    kind, _sep, reader_id = _draft_reader(ctx).partition(":")
    if kind not in ("g", "u") or not reader_id:
        raise ArtifactError("sign_in_required", 403, "sign in to keep answers for your account")
    owner = reader_drafts.Reader(kind=kind, id=reader_id)
    if claimed != owner.key:
        raise ArtifactError("reader_mismatch", 409, "this page was opened by another reader; reload it")
    if limited and not _under_limit(
        limit or reader_drafts.RATE_LIMIT, scope or "artifact-reader-drafts", owner.key, ctx.artifact_id
    ):
        raise QuotaExceeded("too many requests to keep answers; try again in a minute")
    return owner


async def _draft_body(request: Request) -> dict:
    from src.artifacts import reader_drafts

    media_type = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if media_type != "application/json":
        raise ArtifactError("unsupported_media_type", 415, "the body must be sent as application/json")
    declared = request.headers.get("content-length") or ""
    if declared.isdigit() and int(declared) > reader_drafts.BODY_BYTES:
        raise ArtifactError("draft_too_large", 413, "the request is too large")
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > reader_drafts.BODY_BYTES:
            raise ArtifactError("draft_too_large", 413, "the request is too large")
    try:
        payload = json.loads(bytes(body))
    except ValueError as exc:
        raise ArtifactError("invalid_body", 400, "a JSON object body is required") from exc
    if not isinstance(payload, dict):
        raise ArtifactError("invalid_body", 400, "a JSON object body is required")
    return payload


def _audit_draft(ctx: ReaderContext, action: str, version: int, page: str, **extra: Any) -> None:
    guest = {"guest_id": ctx.guest.guest_id} if ctx.guest is not None else {}
    log_safe(
        user_id=(ctx.actor or {}).get("id"),
        action=action,
        resource=f"artifact:{ctx.share_id}",
        params={"version": int(version), "page": page or None, **extra, **guest, "surface": "reader_host"},
    )


@router.get("/p/{share_id}/drafts", dependencies=[Depends(_require_host_scope)])
def list_reader_drafts(
    request: Request,
    cursor: str | None = Query(default=None, max_length=160),
    limit: int = Query(default=50, ge=1, le=100),
    ctx: ReaderContext = _READ,
) -> Response:
    """The versions and pages where this reader has unsent form answers kept on the server:
    ``{"data": [{"version", "page", "fields", "updated_at"}], "has_more", "next_cursor"}``.
    Counts only, never the answers; only the signed-in reader's own."""
    from src.artifacts import reader_drafts

    owner = _draft_owner(ctx, request.headers.get(reader_drafts.READER_HEADER))
    return _data_json(reader_drafts.unsent(ctx.artifact_id, owner, cursor=cursor, limit=limit))


@router.get("/p/{share_id}/drafts/{version}", dependencies=[Depends(_require_host_scope)])
def get_reader_draft(
    request: Request,
    version: int = FastAPIPath(ge=1, le=1_000_000_000),
    page: str = Query(default="", max_length=128),
    ctx: ReaderContext = _READ,
) -> Response:
    """This reader's unsent form answers for one live version (and page):
    ``{"version", "page", "fields": {key: {"v", "rev", "at", "deleted"}}, "sent": {key: hash}, "updated_at"}``,
    where ``sent`` holds, per field, the hash of the value last saved in a form answer."""
    from src.artifacts import reader_drafts

    owner = _draft_owner(ctx, request.headers.get(reader_drafts.READER_HEADER))
    return _data_json(reader_drafts.load(ctx.artifact_id, version, reader_drafts.page_key(page), owner))


@router.put("/p/{share_id}/drafts/{version}", dependencies=[Depends(_require_host_scope)])
async def put_reader_draft(
    request: Request,
    version: int = FastAPIPath(ge=1, le=1_000_000_000),
    page: str = Query(default="", max_length=128),
    ctx: ReaderContext = _READ,
) -> Response:
    """Keep changed form answers for this reader: ``{"fields": {key: {"v", "rev", "at", "deleted"}}}``.

    Each field sent replaces the kept one, so the copy sent last wins. Answers
    ``{"acked": {key: rev}}`` with the revision stored for each field sent."""
    from src.artifacts import reader_drafts

    owner = await asyncio.to_thread(_draft_owner, ctx, request.headers.get(reader_drafts.READER_HEADER))
    key = reader_drafts.page_key(page)
    changes = reader_drafts.parse_changes(await _draft_body(request))

    def _save() -> dict:
        return reader_drafts.save(ctx.artifact_id, version, key, owner, changes, guest=ctx.guest)

    result = await asyncio.to_thread(_save)
    _audit_draft(ctx, "artifact.reader_draft.save", version, key, kept=len(result["acked"]))
    return _data_json(result)


@router.get("/p/{share_id}/receipts/{ref}", dependencies=[Depends(_require_host_scope)])
def get_response_receipt(
    request: Request,
    ref: str = FastAPIPath(max_length=64),
    ctx: ReaderContext = _READ,
) -> Response:
    """Whether this reader's form answer sent with ``ref`` was saved:
    ``{"ref", "version", "page", "created_at"}``, or 404 until it is. Only the
    signed-in reader's own; another reader's ref answers the same 404."""
    from src.artifacts import reader_drafts, response_receipts

    owner = _draft_owner(
        ctx,
        request.headers.get(reader_drafts.READER_HEADER),
        limit=response_receipts.RATE_LIMIT,
        scope="artifact-response-receipts",
    )
    found = response_receipts.receipt(ctx.artifact_id, owner, ref)
    if found is None:
        return _data_json(NotFound("no such receipt").as_dict(), status_code=404)
    return _data_json(found)


@router.delete("/p/{share_id}/drafts/{version}", dependencies=[Depends(_require_host_scope)])
def delete_reader_draft(
    request: Request,
    version: int = FastAPIPath(ge=1, le=1_000_000_000),
    page: str = Query(default="", max_length=128),
    ctx: ReaderContext = _READ,
) -> Response:
    """Remove this reader's unsent form answers for one version (and page) from the server."""
    from src.artifacts import reader_drafts

    owner = _draft_owner(ctx, request.headers.get(reader_drafts.READER_HEADER))
    key = reader_drafts.page_key(page)
    removed = reader_drafts.discard(ctx.artifact_id, version, key, owner, guest=ctx.guest)
    _audit_draft(ctx, "artifact.reader_draft.discard", version, key, removed=removed)
    response = Response(status_code=204)
    apply_chrome_headers(response)
    response.headers["cache-control"] = "private, no-store"
    return response


# ---------------------------------------------------------------------------
# comments (same service methods as the main API)
# ---------------------------------------------------------------------------


def _may_comment_now(ctx: ReaderContext) -> bool:
    from app.artifacts.access import may_comment
    from src.artifacts.guests import guest_may_comment

    if ctx.guest is not None:
        return not ctx.read_only and guest_may_comment(ctx.guest, ctx.artifact)
    return (
        ctx.actor is not None
        and not ctx.read_only
        and may_comment(ctx.level, ctx.artifact)
        and ctx.artifact.get("status") != "trashed"
    )


def _open_comment_count(ctx: ReaderContext) -> int | None:
    try:
        return sum(
            1 for thread in _visible_threads(ctx) if thread.get("status") == "open" and thread.get("origin") != "form"
        )
    except Exception:
        log.warning("open comment count failed for artifact %s", ctx.artifact_id, exc_info=True)
        return None


def _require_page_switch(ctx: ReaderContext, page_id: Any) -> None:
    from src.artifacts.pages import HOME_ALIAS, home_page_id

    if not isinstance(page_id, str) or page_id in (HOME_ALIAS, home_page_id(ctx.artifact_id)):
        return
    if not _page_comments_enabled():
        raise NotFound("Page not found")


def _bind_thread(ctx: ReaderContext, thread_id: str, body: dict) -> None:
    page_id = body.get("page_id")
    if page_id is None:
        stored = _service().get_comment(actor=ctx.service_actor, artifact_id=ctx.artifact_id, thread_id=thread_id)
        _require_page_switch(ctx, stored.get("page_id"))
        return
    if not isinstance(page_id, str):
        raise NotFound("no such comment thread")
    _require_page_switch(ctx, page_id)
    raw = body.get("revision")
    revision = raw if isinstance(raw, int) and not isinstance(raw, bool) else None
    _service().require_thread_binding(
        actor=ctx.service_actor, artifact_id=ctx.artifact_id, thread_id=thread_id, page_id=page_id, revision=revision
    )


def _visible_threads(ctx: ReaderContext) -> list[dict]:
    """The threads this caller may see (service rule: everyone while comments
    are visible to everyone, else Editors all and the rest their own)."""
    return _service().list_comments(actor=ctx.service_actor, artifact_id=ctx.artifact_id)["data"]


def _comment_images_on(ctx: ReaderContext) -> bool:
    from src.artifacts import assets as asset_service

    return ctx.actor is not None and asset_service.switch_on()


def _anchor_staleness(artifact_id: str, head_version: int, anchored: list[dict]) -> dict[str, dict]:
    groups: dict[str | None, list[dict]] = {}
    for row in anchored:
        page = row.get("page_id")
        groups.setdefault(None if page in (None, "home") else page, []).append(row)
    found: dict[str, dict] = {}
    for page, rows in groups.items():
        try:
            found.update(
                _service().anchor_resolutions(artifact_id, page, head_version if page is None else None, rows) or {}
            )
        except ArtifactError:
            continue
    return found


@router.get("/p/{share_id}/comments", dependencies=[Depends(_require_host_scope)])
def list_comments(
    status: str | None = None,
    kind: str | None = None,
    page_id: str | None = Query(default=None, max_length=64),
    revision: int | None = Query(default=None, ge=1, le=1_000_000),
    ctx: ReaderContext = _READ,
) -> Response:
    """Passage and document comments the caller may see, with ``counts`` per
    status, ``scope`` (``all`` / ``own``) and ``may_comment``.

    With ``page_id`` and ``revision`` every passage thread also carries its
    immutable ``anchor`` and a ``resolution`` computed against that revision.
    Every passage thread carries ``anchor_stale``: true when its quoted passage
    is no longer found exactly once in the version readers see (or in
    ``revision``), so the page can say the text changed since the comment."""
    _require_page_switch(ctx, page_id)
    out = _service().list_comments(
        actor=ctx.service_actor, artifact_id=ctx.artifact_id, status=status, kind=kind, page_id=page_id
    )
    resolutions = None
    if page_id is not None:
        resolutions = _service().anchor_resolutions(ctx.artifact_id, page_id, revision, out["data"])
    staleness = resolutions
    anchored = [row for row in out["data"] if row.get("selector")]
    if staleness is None and anchored and ctx.artifact.get("head_version") is not None:
        staleness = _anchor_staleness(ctx.artifact_id, ctx.artifact["head_version"], anchored)
    names = _author_names(ctx.artifact_id, out["data"], signed_in=ctx.actor is not None)
    response = JSONResponse(
        {
            "share_id": ctx.share_id,
            "status": lifecycle.visible_status(ctx.artifact["status"]),
            "head_version": ctx.artifact.get("head_version"),
            "comments_open": bool(ctx.artifact.get("comments_open", True)),
            "comments_visible": bool(ctx.artifact.get("comments_visible", True)),
            "form_responses": bool(ctx.artifact.get("form_responses", False)),
            "scope": out["scope"],
            "counts": out["counts"],
            "may_comment": bool(out["may_comment"]) and not ctx.read_only,
            "may_attach_images": bool(out["may_comment"]) and not ctx.read_only and _comment_images_on(ctx),
            "may_moderate": out["may_moderate"],
            "guest_visibility": _member_guest_visibility(ctx),
            "threads": _thread_payload(
                out["data"],
                names,
                (ctx.actor or {}).get("id"),
                ctx.artifact_id,
                resolutions=resolutions,
                staleness=staleness,
                imported_first=original_dates.imported_first(ctx.artifact),
                viewer_guest_id=ctx.guest.guest_id if ctx.guest is not None else None,
            ),
        }
    )
    apply_chrome_headers(response)
    return response


@router.get("/p/{share_id}/comments/mentionable", dependencies=[Depends(_require_host_scope)])
def mentionable_people(
    q: str = "", thread: str | None = Query(default=None, max_length=64), ctx: ReaderContext = _READ
) -> Response:
    people = _service().mentionable_people(
        actor=ctx.service_actor, artifact_id=ctx.artifact_id, query=q, thread_id=thread
    )
    response = JSONResponse({"data": people})
    apply_chrome_headers(response)
    return response


def _require_comment_gate(ctx: ReaderContext) -> None:
    """Refuse a write the reader plainly may not make, before the service.

    The service re-checks this (``_require_comment_authority``) and is the
    authority; doing it here as well means an anonymous link holder, or a
    Reader while commenting is limited to Commenters, gets a ``403`` from the
    route instead of a trip through the storage layer. Both must agree, and
    ``app.artifacts.access.may_comment`` is the one function they share.
    """
    from app.artifacts.access import may_comment
    from src.artifacts.errors import InsufficientLevel
    from src.artifacts.guests import guest_may_comment

    if ctx.guest is not None:
        if not guest_may_comment(ctx.guest, ctx.artifact):
            raise InsufficientLevel(
                "a guest Reader can read this artifact but not comment on it",
                hint="ask the person who invited you to make you a Commenter",
            )
        return
    if ctx.actor is None:
        raise InsufficientLevel(
            "commenting needs a signed-in reader", hint=f"sign in to this {get_instance_brand_short()} instance"
        )
    if not may_comment(ctx.level, ctx.artifact):
        raise InsufficientLevel("commenting is not open to you on this artifact")


def _require_guest_commenter(ctx: ReaderContext) -> None:
    if ctx.guest is not None:
        _require_comment_gate(ctx)


@router.post("/p/{share_id}/comments", dependencies=[Depends(_require_host_scope)])
async def create_comment(request: Request, ctx: ReaderContext = _READ) -> Response:
    """Add a comment.

    With ``exact`` (and optionally ``prefix``/``suffix``) it is a PASSAGE
    comment anchored to that quote in ``version`` (the head by default) — the
    quote is re-verified SERVER-side against that version's text by the
    service, because the selector arrived from a page that embedded
    author-controlled script (spec §8.4). Without ``exact`` it is a DOCUMENT
    comment: ``{"body": "<markdown>", "title"?, "version"?}``.
    """
    _require_comment_gate(ctx)
    body = await _json_body(request)
    raw_version = body.get("version")
    version = raw_version if isinstance(raw_version, int) and not isinstance(raw_version, bool) else None
    text = body.get("body") if isinstance(body.get("body"), str) else ""
    exact = body.get("exact") if isinstance(body.get("exact"), str) else ""
    mentions = body.get("mentions")
    page_id = body.get("page_id")
    if page_id is not None and not isinstance(page_id, str):
        page_id = ""
    _require_page_switch(ctx, page_id)

    def _create() -> dict:
        # Blocking database work: run off the event loop (review #9).
        if exact:
            number = version if version is not None else _service().comment_default_revision(ctx.artifact_id, page_id)
            if number is None:
                raise NotFound("this artifact has no live version")
            thread = _service().create_comment(
                actor=ctx.service_actor,
                artifact_id=ctx.artifact_id,
                body=text,
                version_number=int(number),
                selector={
                    "exact": exact,
                    "prefix": body.get("prefix") or "",
                    "suffix": body.get("suffix") or "",
                },
                mentions=mentions,
                page_id=page_id,
            )
        else:
            thread = _service().create_comment(
                actor=ctx.service_actor,
                artifact_id=ctx.artifact_id,
                body=text,
                version_number=version,
                title=body.get("title") if isinstance(body.get("title"), str) else None,
                mentions=mentions,
                page_id=page_id,
            )
        _audit_comment(
            ctx,
            "artifact.comment.create",
            thread["id"],
            kind=thread["kind"],
            mentions=len(thread.get("mentions") or []),
        )
        return thread

    thread = await asyncio.to_thread(_create)
    response = JSONResponse(
        {"id": thread["id"], "kind": thread["kind"], "version_number": thread["version_number"], "status": "open"},
        status_code=201,
    )
    apply_chrome_headers(response)
    return response


@router.post("/p/{share_id}/comment-images", dependencies=[Depends(_require_host_scope)])
async def upload_comment_image(request: Request, ctx: ReaderContext = _READ) -> Response:
    """Upload one image for a comment or reply: the raw bytes as
    ``application/octet-stream``, a signed-in reader who may comment only."""
    from app.artifacts import comment_image_upload
    from src.artifacts.errors import InsufficientLevel

    _require_comment_gate(ctx)
    if ctx.guest is not None:
        raise InsufficientLevel("a guest cannot attach images to comments")
    row, created, user_id = await comment_image_upload.receive(
        request, svc=_service(), actor=ctx.service_actor, artifact=ctx.artifact
    )
    await asyncio.to_thread(
        log_safe,
        user_id=user_id,
        action="artifact.comment.image_upload",
        resource=f"artifact:{ctx.share_id}",
        params={
            "sha256": row["sha256"],
            "size": int(row["size"]),
            "deduplicated": not created,
            "surface": "reader_host",
        },
    )
    response = JSONResponse(comment_image_upload.body(row), status_code=201 if created else 200)
    apply_chrome_headers(response)
    return response


def _reader_comment_image(ctx: ReaderContext, thread_id: str, sha256: str) -> dict | None:
    from src.artifacts import assets as asset_service
    from src.artifacts.asset_refs import HASH, assets_repo

    repo = assets_repo()
    if repo is None or not HASH.fullmatch(sha256) or not asset_service.switch_on():
        return None
    try:
        stored = _service().get_comment(actor=ctx.service_actor, artifact_id=ctx.artifact_id, thread_id=thread_id)
        _require_page_switch(ctx, stored.get("page_id"))
    except ArtifactError:
        return None
    row: dict | None = repo.comment_image(ctx.artifact_id, thread_id, sha256)
    return row


@router.api_route(
    "/p/{share_id}/comments/{thread_id}/images/{sha256}",
    methods=["GET", "HEAD"],
    dependencies=[Depends(_require_host_scope)],
)
async def comment_image(request: Request, thread_id: str, sha256: str, ctx: ReaderContext = _READ) -> Response:
    """An image attached to a comment thread, for a reader who can see that
    thread on this host's own pages; every refusal is the same empty 404."""
    from app.artifacts import asset_delivery, comment_image_upload

    site = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if site not in ("", "same-origin", "none"):
        return asset_delivery.not_found()
    row = await asyncio.to_thread(_reader_comment_image, ctx, thread_id, sha256)
    return await comment_image_upload.respond(request, row)


@router.post("/p/{share_id}/comments/{thread_id}/replies", dependencies=[Depends(_require_host_scope)])
async def reply(thread_id: str, request: Request, ctx: ReaderContext = _READ) -> Response:
    _require_comment_gate(ctx)
    body = await _json_body(request)
    await asyncio.to_thread(_bind_thread, ctx, thread_id, body)

    def _reply() -> dict:
        # Blocking database work: run off the event loop (review #9).
        row = _service().reply(
            actor=ctx.service_actor,
            artifact_id=ctx.artifact_id,
            thread_id=thread_id,
            body=body.get("body") or "",
            mentions=body.get("mentions"),
        )
        _audit_comment(ctx, "artifact.comment.reply", thread_id, mentions=len(row.get("mentions") or []))
        return row

    row = await asyncio.to_thread(_reply)
    response = JSONResponse({"id": row["id"]}, status_code=201)
    apply_chrome_headers(response)
    return response


@router.post("/p/{share_id}/comments/{thread_id}/status", dependencies=[Depends(_require_host_scope)])
async def comment_status(thread_id: str, request: Request, ctx: ReaderContext = _READ) -> Response:
    """``{"status": "addressed"|"dismissed"|"open", "addressed_in_version"?,
    "note"?}``. NOT gated by ``_require_comment_gate``: deciding on a comment
    stays available when commenting is closed or the artifact is trashed
    — the service's rule (Editors; an author withdrawing their own open
    comment) is the authority here."""
    _require_guest_commenter(ctx)
    body = await _json_body(request)
    await asyncio.to_thread(_bind_thread, ctx, thread_id, body)
    raw_version = body.get("addressed_in_version")

    def _set_status() -> dict:
        # Blocking database work: run off the event loop (review #9).
        row = _service().set_comment_status(
            actor=ctx.service_actor,
            artifact_id=ctx.artifact_id,
            thread_id=thread_id,
            status=str(body.get("status") or ""),
            addressed_in_version=raw_version
            if isinstance(raw_version, int) and not isinstance(raw_version, bool)
            else None,
            note=body.get("note") if isinstance(body.get("note"), str) else None,
        )
        _audit_comment(ctx, "artifact.comment.status", thread_id, status=row["status"])
        return row

    row = await asyncio.to_thread(_set_status)
    response = JSONResponse(
        {"id": row["id"], "status": row["status"], "addressed_in_version": row.get("addressed_in_version")}
    )
    apply_chrome_headers(response)
    return response


@router.delete("/p/{share_id}/comments/{thread_id}", dependencies=[Depends(_require_host_scope)])
def delete_thread(thread_id: str, ctx: ReaderContext = _READ) -> Response:
    _require_guest_commenter(ctx)
    _service().delete_thread(actor=ctx.service_actor, artifact_id=ctx.artifact_id, thread_id=thread_id)
    _audit_comment(ctx, "artifact.comment.delete", thread_id)
    response = Response(status_code=204)
    apply_chrome_headers(response)
    return response


async def _json_body(request: Request) -> dict:
    # ``application/json`` only. ``text/plain`` (and the form types) are
    # CORS-"simple": a cross-origin page can send them with no preflight, so
    # parsing them as JSON would let a forged write carry a real body.
    media_type = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if media_type != "application/json" and not (
        media_type.startswith("application/") and media_type.endswith("+json")
    ):
        raise ArtifactError("unsupported_media_type", 415, "the body must be sent as application/json")
    try:
        payload = await request.json()
    except Exception as exc:
        raise ArtifactError("invalid_body", 400, "a JSON object body is required") from exc
    if not isinstance(payload, dict):
        raise ArtifactError("invalid_body", 400, "a JSON object body is required")
    return payload


def _audit_comment(ctx: ReaderContext, action: str, thread_id: str, **extra: Any) -> None:
    """One audit row per comment mutation on the host.

    Says more than the fallback middleware could: WHICH thread (and, for a
    new one, its kind). No body, no quote, no selector — content never enters
    ``params``.
    """
    guest = {"guest_id": ctx.guest.guest_id} if ctx.guest is not None else {}
    log_safe(
        user_id=(ctx.actor or {}).get("id"),
        action=action,
        resource=f"artifact:{ctx.share_id}",
        params={"thread": thread_id, **extra, **guest, "surface": "reader_host"},
    )


# ---------------------------------------------------------------------------
# live data (wave 2, spec §2.3)
# ---------------------------------------------------------------------------


def _data_json(payload: dict, status_code: int = 200) -> Response:
    """Every data answer: Agnes's own JSON, never cached, never sandboxed."""
    response = JSONResponse(payload, status_code=status_code)
    apply_chrome_headers(response)
    response.headers["cache-control"] = "private, no-store"
    return response


def _viewer_hold(ctx: DataContext) -> dict | None:
    """Why ``viewer`` data is held for the page this token was minted for, or
    ``None`` when it may flow (``src/artifacts/code_review.py::viewer_hold``).

    Keyed on the token's ``ver`` claim — the version the page was RENDERED
    from, i.e. the script the rows would reach — not the head: an old
    ``/v/{n}`` page runs old code. Re-checked on every call: the version's
    publisher must still be an approved live-data author and the version's
    security review must be ``approved`` and bound to its content. ``shared``
    mode is unaffected (its rows are one service account's, the same for
    every reader, and never the reader's own)."""
    if (ctx.artifact.get("data_mode") or "none") != "viewer":
        return None
    from src.artifacts.code_review import request_current_review, viewer_hold

    request_current_review(ctx.artifact, ctx.current_version)
    return viewer_hold(ctx.artifact, (ctx.claims or {}).get("ver"))


def _runs_with_own_sign_in(manifest: Any) -> bool:
    from src.artifacts import certified_entries

    return bool(getattr(manifest, "fetches", None)) or certified_entries.manifest_reads_inputs(manifest)


@router.get("/p/{share_id}/data", dependencies=[Depends(_require_host_scope)])
@read_once_per_request
def data_manifest(ctx: DataContext = _DATA_READ, live=_LIVE) -> Response:
    """What this document may ask for, and how fresh it currently is.

    For a held ``viewer`` version the manifest still lists the queries (names
    and descriptions, never rows) but carries none of this reader's cached
    state — not even a row count — plus ``held`` with the reason the reader
    chrome shows."""
    hold = _viewer_hold(ctx)
    from src.artifacts.data_approvals import open_manifest

    manifest = open_manifest(
        ctx.artifact, ctx.reader, live.manifest_for(ctx.artifact, viewer=None if hold else ctx.user)
    )
    if hold or ctx.user is None or view_as_refresh_refused(ctx.artifact, ctx.claims):
        # A public-snapshot reader reads; it never refreshes. Nor does a
        # view-as session on a shared snapshot (read-only by design), nor a
        # page whose viewer data is held.
        manifest["can_refresh"] = False
        manifest["next_allowed_at"] = None
        for entry in manifest["queries"]:
            entry["auto_refresh_due"] = False
    manifest["held"] = hold
    manifest["numbers"] = verifiable_numbers_capability(ctx.artifact, signed_in=ctx.user is not None, live=live)
    if not hold and direct_open_offered(ctx, live):
        manifest["direct"] = True
    from src.artifacts import prepared_numbers

    prepared = None if hold or ctx.user is None else prepared_numbers.manifest_flag(ctx.artifact, ctx.claims, ctx.user)
    if prepared is not None:
        manifest["prepared"] = prepared
    return _data_json(manifest)


@router.get("/p/{share_id}/data/jobs/{job_id}", dependencies=[Depends(_require_host_scope)])
def data_job(job_id: str, ctx: DataContext = _DATA) -> Response:
    """The status of a refresh job — this artifact's jobs and no others.

    A job id is guessable enough that "does it exist" must not be an answer
    about somebody else's artifact, so a row whose payload names a different
    artifact reads as absent.

    Declared BEFORE ``/data/{name}`` because FastAPI matches in registration
    order and ``jobs`` is a perfectly good query name otherwise.
    """
    from src.repositories import jobs_repo

    row = jobs_repo().get(job_id)
    # The repo decodes the column as ``payload_json``; ``payload`` is what
    # the in-memory fakes hand back.
    payload = (row or {}).get("payload_json") or (row or {}).get("payload") or {}
    if row is None or str(payload.get("artifact_id") or "") != ctx.artifact_id:
        raise NotFound("no such refresh job")
    # The enqueue-time ``generation`` is only the target computed before the
    # worker ran; a finished job's own ``result`` (merged into the payload
    # by the jobs repo on completion) carries the generation it actually
    # committed, or found current when a concurrent refresh beat it.
    result = payload.get("result")
    generation = payload.get("generation")
    if isinstance(result, dict) and result.get("generation") is not None:
        generation = result["generation"]
    return _data_json(
        {
            "job_id": str(row["id"]),
            "status": row.get("status"),
            "error": row.get("error"),
            "generation": generation,
        }
    )


@router.get("/p/{share_id}/fetch-progress", dependencies=[Depends(_require_host_scope)])
def data_fetch_progress(request: Request, ctx: DataContext = _DATA, live=_LIVE) -> Response:
    """How far the caller's own MCP fetch run has got: ``{state: "idle"}``, or
    ``{state: "running", phase, started_at, fetches: [{name, source,
    pages_received, pages_expected, state}]}``.

    Only the run of this reader's own fetch plan is read, and only once every
    check a data refresh takes has passed: viewer mode, no held version, a
    supported person identity, the feature and admission gates and current
    tool authorization. Any refusal answers ``idle`` and carries no counts.
    """
    if (ctx.artifact.get("data_mode") or "none") != "viewer" or ctx.user is None or _viewer_hold(ctx):
        return _data_json({"state": "idle"})
    manifest = live.manifest(ctx.artifact)
    if not getattr(manifest, "fetches", None):
        return _data_json({"state": "idle"})
    live.require_person_session(ctx.artifact, ctx.user, request)
    from src.artifacts import fetch_live

    if fetch_live.gate_failure(manifest, ctx.user, ctx.artifact) is not None:
        return _data_json({"state": "idle"})
    return _data_json(fetch_live.progress_for(live, ctx.artifact, manifest, ctx.user))


@router.post("/p/{share_id}/data/token", dependencies=[Depends(_require_host_scope)])
def data_token_renew(request: Request, share_id: str) -> Response:
    """Trade a still-valid data token for a fresh one (``{token, expires_in}``).

    The helper calls this before its token runs out, so a page left open
    keeps its live data. Every access rule is re-taken, not extended
    (:func:`app.artifacts.reader_auth.renew_data_token`); an expired token
    is refused and the page has to be reloaded. Declared before
    ``/data/{name}`` for the same reason as ``/data/jobs``.
    """
    token, expires_in = renew_data_token(request, share_id)
    return _data_json({"token": token, "expires_in": expires_in})


@router.get("/p/{share_id}/data/{name}", dependencies=[Depends(_require_host_scope)])
@read_once_per_request
def data_snapshot(name: str, request: Request, ctx: DataContext = _DATA_READ, live=_LIVE) -> Response:
    """One query's current result.

    ``viewer`` mode answers ``409 refresh_required`` rather than ``404`` when
    there is nothing cached: the result exists, it just has to be computed
    for THIS reader, and the helper knows to follow a 409 with a refresh.
    """
    hold = _viewer_hold(ctx)
    if hold:
        from src.artifacts.code_review import hold_error

        raise hold_error(hold)
    if ctx.user is not None and (ctx.artifact.get("data_mode") or "none") == "viewer":
        if _runs_with_own_sign_in(live.manifest(ctx.artifact)):
            live.require_person_session(ctx.artifact, ctx.user, request)
    snapshot = _served_snapshot(ctx, name, live.snapshot(ctx.artifact, name, viewer=ctx.user))
    if snapshot is None:
        raise _no_snapshot(ctx)
    refusal = row_cap.refused_snapshot(snapshot)
    if refusal is not None:
        raise refusal
    return _data_json(snapshot)


def _served_snapshot(ctx: DataContext, name: str, snapshot: dict | None) -> dict | None:
    from src.artifacts.data_approvals import result_closed

    if snapshot is None or result_closed(ctx.artifact, ctx.reader, name, snapshot.get("generation")):
        return None
    if ctx.user is None and isinstance(snapshot.get("verification"), dict):
        return {
            **snapshot,
            "verification": {**snapshot["verification"], "approved_by_email": None, "certified_by_email": None},
        }
    return snapshot


def _no_snapshot(ctx: DataContext) -> ArtifactError:
    if (ctx.artifact.get("data_mode") or "none") == "viewer":
        return ArtifactError("refresh_required", 409, "this query has not been run for you yet")
    return ArtifactError("no_snapshot", 404, "no snapshot for this query yet")


def _refusal(error: ArtifactError) -> dict:
    return {"status": error.status, "body": error.as_dict()}


_ENCODE_CHUNK_BYTES = 262144
_ENCODE_CHUNK_ROWS = 4096


def _compact(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def _encoded_entry(entry: Any, budget: int | None) -> list[bytes] | None:
    rows = entry.get("rows") if isinstance(entry, dict) else None
    if not isinstance(rows, list):
        piece = _compact(entry)
        return [piece] if budget is None or len(piece) <= budget else None
    head = _compact({key: value for key, value in entry.items() if key != "rows"})
    pieces = [head[:-1] + (b',"rows":[' if len(head) > 2 else b'"rows":[')]
    size = len(pieces[0]) + 2
    if budget is not None and size > budget:
        return None
    start, step = 0, 1
    while start < len(rows):
        chunk = _compact(rows[start : start + step])[1:-1]
        size += len(chunk) + (1 if start else 0)
        if budget is not None and size > budget:
            return None
        pieces.append(b"," + chunk if start else chunk)
        start += step
        step = max(1, min(_ENCODE_CHUNK_ROWS, step * _ENCODE_CHUNK_BYTES // max(len(chunk), 1)))
    pieces.append(b"]}")
    return pieces


def _encoded_object(members: list[tuple[str, list[bytes]]]) -> list[bytes]:
    pieces = [b"{"]
    for index, (key, value) in enumerate(members):
        pieces.append((b"," if index else b"") + _compact(key) + b":")
        pieces.extend(value)
    pieces.append(b"}")
    return pieces


def _wire_size(pieces: list[bytes]) -> int:
    return sum(len(piece) for piece in pieces)


@read_once_per_request
def _viewer_refresh_answer(request: Request, ctx: DataContext, live: Any, answer: dict) -> list[bytes]:
    raw = answer.get("results") or {}
    meta = [(key, [_compact(value)]) for key, value in answer.items() if key != "results"]
    hold = _viewer_hold(ctx)
    if hold:
        from src.artifacts.code_review import hold_error

        refused = dict.fromkeys(raw, _refusal(hold_error(hold)))
        empty = [*meta, ("results", [b"{}"]), ("snapshots", [b"{}"])]
        return _encoded_object([*empty, ("refused", [_compact(refused)]), ("omitted", [b"[]"])])
    if _runs_with_own_sign_in(live.manifest(ctx.artifact)):
        live.require_person_session(ctx.artifact, ctx.user, request)
    served, refused = _served_split(ctx, live, None)
    kept = {name: entry for name, entry in raw.items() if name not in refused}
    return _bounded_seed(live, meta, served, refused, kept)


def _without_rows(entry: Any) -> Any:
    return {key: value for key, value in entry.items() if key != "rows"} if isinstance(entry, dict) else entry


def _served_split(ctx: DataContext, live: Any, names: list[str] | None) -> tuple[dict[str, dict], dict[str, dict]]:
    served: dict[str, dict] = {}
    refused: dict[str, dict] = {}
    for name, snapshot in live.viewer_snapshots(ctx.artifact, viewer=ctx.user, names=names).items():
        entry = _served_snapshot(ctx, name, snapshot)
        capped = row_cap.refused_snapshot(entry)
        if entry is None:
            refused[name] = _refusal(_no_snapshot(ctx))
        elif capped is not None:
            refused[name] = _refusal(capped)
        else:
            served[name] = entry
    return served, refused


def _row_pieces(rows: list) -> list[bytes]:
    pieces: list[bytes] = []
    start, step = 0, 1
    while start < len(rows):
        chunk = _compact(rows[start : start + step])[1:-1]
        pieces.append(b"," + chunk if start else chunk)
        start += step
        step = max(1, min(_ENCODE_CHUNK_ROWS, step * _ENCODE_CHUNK_BYTES // max(len(chunk), 1)))
    return pieces


def _around_rows(entry: dict, rows: list[bytes]) -> list[bytes]:
    head = _compact({key: value for key, value in entry.items() if key != "rows"})
    return [head[:-1] + (b',"rows":[' if len(head) > 2 else b'"rows":['), *rows, b"]}"]


class _Results:
    def __init__(self, results: dict[str, Any] | None) -> None:
        self.entries = results or {}
        self.rows = {
            name: _row_pieces(entry["rows"])
            for name, entry in self.entries.items()
            if isinstance(entry, dict) and isinstance(entry.get("rows"), list)
        }
        self.full = {
            name: _around_rows(entry, self.rows[name]) if name in self.rows else (_encoded_entry(entry, None) or [])
            for name, entry in self.entries.items()
        }
        self.stub = {
            name: [_compact(_without_rows(entry))] if name in self.rows else self.full[name]
            for name, entry in self.entries.items()
        }

    def saving(self, name: str) -> int:
        if name not in self.entries:
            return 0
        return _wire_size(self.full[name]) - _wire_size(self.stub[name])

    def same_rows(self, name: str, snapshot: dict) -> bool:
        return name in self.rows and snapshot.get("rows") == self.entries[name]["rows"]

    def member(self, seeded: set[str]) -> tuple[str, list[bytes]]:
        members = [(name, self.stub[name] if name in seeded else self.full[name]) for name in self.entries]
        return ("results", _encoded_object(members))


def _bounded_seed(
    live: Any,
    head: list[tuple[str, list[bytes]]],
    served: dict[str, dict],
    refused: dict[str, dict],
    results: dict[str, Any] | None = None,
) -> list[bytes]:
    encoded = _Results(results)
    full = [*head, encoded.member(set())] if results is not None else head
    tail = [("refused", [_compact(refused)])]
    reserved = _encoded_object([*full, ("snapshots", [b"{}"]), *tail, ("omitted", [_compact(sorted(served))])])
    room = int(live.limits.get("max_result_bytes") or 0) - _wire_size(reserved)
    snapshots: list[bytes] = []
    seeded: set[str] = set()
    omitted: list[str] = []
    for name in sorted(served, key=lambda n: (served[n].get("row_count") or 0, n)):
        key = (b"," if snapshots else b"") + _compact(name) + b":"
        saving = encoded.saving(name)
        pieces: list[bytes] | None
        if encoded.same_rows(name, served[name]):
            pieces = _around_rows(served[name], encoded.rows[name])
            if len(key) + _wire_size(pieces) - saving > room:
                pieces = None
        else:
            budget = room + saving - len(key)
            pieces = _encoded_entry(served[name], budget) if budget > 0 else None
        if pieces is None:
            omitted.append(name)
            continue
        room -= len(key) + _wire_size(pieces) - saving
        snapshots += [key, *pieces]
        seeded.add(name)
    omitted.sort()
    if results is not None:
        head = [*head, encoded.member(seeded)]
    members = [*head, ("snapshots", [b"{", *snapshots, b"}"]), *tail, ("omitted", [_compact(omitted)])]
    return _encoded_object(members)


def _grouped(pieces: list[bytes]) -> Iterator[bytes]:
    group: list[bytes] = []
    size = 0
    for piece in pieces:
        group.append(piece)
        size += len(piece)
        if size >= _ENCODE_CHUNK_BYTES:
            yield b"".join(group)
            group, size = [], 0
    if group:
        yield b"".join(group)


def _data_body(pieces: list[bytes]) -> Response:
    response = StreamingResponse(_grouped(pieces), media_type="application/json")
    apply_chrome_headers(response)
    response.headers["cache-control"] = "private, no-store"
    return response


@router.post("/p/{share_id}/data/refresh", dependencies=[Depends(_require_host_scope)])
def data_refresh(request: Request, progressive: bool = False, ctx: DataContext = _DATA, live=_LIVE) -> Response:
    """Ask for fresh data, in whichever way this artifact's mode allows.

    ``shared`` never runs the queries on the request thread: it enqueues ONE
    deduplicated worker job under the backing account and answers ``202``
    with the job id, because ten readers pressing Refresh are one query run
    and a reader's browser is not a place to hold a 60-second query open.
    ``viewer`` runs as that reader — the rows are that reader's own and
    nothing else could produce them. Inline it answers ``200`` with the rows;
    with ``?progressive=1`` it answers ``202 {run_id, sequence,
    poll_after_ms, lease_s}`` at once and the run continues in this process,
    followed through ``GET /p/{share_id}/data/refresh/{run_id}``.

    Inside the cadence, neither is an error: the answer is the last result
    plus ``next_allowed_at``, because the caller is a panel rendering itself,
    and a ``429`` would just make it show nothing.
    """
    entered = refresh_timing.clock()
    mode = ctx.artifact.get("data_mode") or "none"
    if mode == "none":
        raise ArtifactError("data_disabled", 409, "this artifact does not have live data")
    if mode == "viewer":
        hold = _viewer_hold(ctx)
        if hold:
            # Refused BEFORE any query runs: a held version costs the
            # warehouse nothing and produces no rows anywhere.
            from src.artifacts.code_review import hold_error

            raise hold_error(hold)
        if _runs_with_own_sign_in(live.manifest(ctx.artifact)):
            live.require_person_session(ctx.artifact, ctx.user, request)
        if progressive:
            from app.artifacts import viewer_refresh_runs

            run = viewer_refresh_runs.start(ctx, live, request, entered)
            if run is not None:
                return _data_json(
                    {
                        "run_id": run.id,
                        "status": "running",
                        "sequence": 0,
                        "poll_after_ms": viewer_refresh_runs.POLL_AFTER_MS,
                        "lease_s": viewer_refresh_runs.LEASE_S,
                    },
                    status_code=202,
                )
        timing = refresh_timing.begin(
            "inline_fallback" if progressive else "inline",
            user_id=ctx.user_id,
            share_id=str(ctx.artifact.get("share_id") or ""),
            entered=entered,
            request=request,
        )
        refresh_timing.admitted(timing, entered)
        status, failure = "failed", None
        try:
            with refresh_timing.active(timing):
                answer = live.refresh_viewer(ctx.artifact, viewer=ctx.user)
                from src.artifacts import prepared_numbers

                with refresh_timing.phase("keep_ms"):
                    prepared_numbers.keep_after_open(live, ctx.artifact, ctx.user, ctx.claims, request)
            status = "done"
        except Exception as exc:
            failure = exc
            raise
        finally:
            refresh_timing.finish(timing, status=status, error_type=refresh_timing.error_code(failure))
        return _data_body(_viewer_refresh_answer(request, ctx, live, answer))
    from src.artifacts.data_approvals import open_manifest
    from src.artifacts.live_data import shared_refresh_pending

    if shared_refresh_pending(live, ctx.artifact) is not None:
        manifest = open_manifest(ctx.artifact, ctx.reader, live.manifest_for(ctx.artifact, viewer=ctx.user))
        return _data_json(
            {
                "refreshed": False,
                "generation": manifest.get("generation"),
                "next_allowed_at": manifest.get("next_allowed_at"),
                "queries": manifest.get("queries"),
            }
        )
    job_id = live.enqueue_refresh(ctx.artifact_id, ctx.user_id)
    manifest = live.manifest_for(ctx.artifact, viewer=ctx.user)
    log_safe(
        user_id=ctx.user_id,
        action="artifact.data.refresh",
        resource=f"artifact:{ctx.artifact['share_id']}",
        params={"job": job_id, "mode": mode, "surface": "reader_host"},
    )
    # How long the helper keeps following this job: the worker's own ceiling
    # for one run (every query of a full bundle at the configured query
    # timeout, plus margin) -- past it, the run is no longer expected to land.
    from app.worker.kinds import _artifacts_refresh_lease_ttl_s

    return _data_json(
        {
            "job_id": job_id,
            "generation": manifest.get("generation"),
            "next_allowed_at": manifest.get("next_allowed_at"),
            "max_wait_s": _artifacts_refresh_lease_ttl_s(),
        },
        status_code=202,
    )


@router.get("/p/{share_id}/data/refresh/{run_id}", dependencies=[Depends(_require_host_scope)])
def data_refresh_progress(
    run_id: str,
    request: Request,
    after: int = Query(0, ge=0, le=1000000),
    ctx: DataContext = _DATA,
    live=_LIVE,
) -> Response:
    """How far this reader's progressive ``viewer`` refresh has got.

    The run id only locates the run: it answers only to a token of the same
    reader, artifact, rendered version, query set and session binding that
    started it, and every call re-takes the checks a refresh takes. Each
    call keeps the run alive; with no call for ``lease_s`` it schedules no
    more queries. ``completed`` names the entries committed since
    ``after``; ``snapshots``, ``refused`` and ``omitted`` describe those
    entries exactly as the refresh answer does.
    """
    if (ctx.artifact.get("data_mode") or "none") != "viewer":
        raise ArtifactError("refresh_run_unknown", 404, "no such refresh for this page")
    return _data_body(_viewer_progress_answer(request, ctx, live, run_id, after))


def direct_open_offered(ctx: DataContext, live: Any) -> bool:
    return ctx.user is not None and not render_bound(ctx.claims or {}) and _direct_open_offered_for(ctx.artifact, live)


DIRECT_BODY_MAX_BYTES = 65536


async def _direct_body(request: Request) -> dict:
    media_type = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if media_type != "application/json":
        raise ArtifactError("unsupported_media_type", 415, "the body must be sent as application/json")
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > DIRECT_BODY_MAX_BYTES:
        raise _direct_body_too_large()
    received = bytearray()
    async for chunk in request.stream():
        received.extend(chunk)
        if len(received) > DIRECT_BODY_MAX_BYTES:
            raise _direct_body_too_large()
    try:
        payload = json.loads(bytes(received))
    except ValueError as exc:
        raise ArtifactError("invalid_body", 400, "a JSON object body is required") from exc
    if not isinstance(payload, dict):
        raise ArtifactError("invalid_body", 400, "a JSON object body is required")
    return payload


def _direct_body_too_large() -> ArtifactError:
    return ArtifactError(
        "body_too_large", 413, f"the request body is over {DIRECT_BODY_MAX_BYTES} bytes; name fewer queries"
    )


@router.post("/p/{share_id}/data/query", dependencies=[Depends(_require_host_scope)])
async def data_query(request: Request, ctx: DataContext = _DATA, live=_LIVE) -> Response:
    """Run the named queries of a per-reader report for this reader and stream each result as it finishes.

    Body ``{queries: [name | {name, params} | {name, filters, time_range}, ...],
    generation}``: a name runs with the published defaults; an object runs a
    sql entry with the reader's own parameters, or a verified-metric entry
    with the reader's own filters, checked exactly as ``/data/{name}/runs``
    checks them before anything runs; an object refused by those checks gets
    its own error line and does not run, and objects with the same values run
    once and answer with one line whose ``items`` names every position. Each runs as this reader, at most the
    reader's live-data query slots at once. The answer is
    ``application/x-ndjson``: one line per query in the order they finish,
    ``{name, generation, item?, columns, rows, row_count, truncated,
    refreshed_at, ms, filters?}`` or ``{name, generation, item?, error: {code,
    status, message}}``, then ``{done: true, generation}``; ``item`` is the
    position of an object in ``queries`` and ``filters`` echoes its values.
    Nothing is kept on the server. With the ``artifact_live_direct`` switch off, or for a report
    that is not per-reader, it answers ``404 direct_unavailable`` and the page
    uses the refresh.
    """
    import asyncio
    from functools import partial

    from starlette.concurrency import run_in_threadpool

    from app.artifacts import direct_stream
    from src.artifacts.compute import ArtifactCompute, ComputeContext

    entered = refresh_timing.clock()
    core = ArtifactCompute(live)
    context = ComputeContext.for_reader(ctx, request)
    available = await run_in_threadpool(core.refuse_unavailable, context)
    timing = refresh_timing.begin(
        "direct",
        user_id=ctx.user_id,
        share_id=str(ctx.artifact.get("share_id") or ""),
        entered=entered,
        request=request,
    )
    try:
        body = await _direct_body(request)
    except Exception as exc:
        refresh_timing.admitted(timing, entered)
        await run_in_threadpool(
            refresh_timing.finish, timing, status="refused", error_type=refresh_timing.error_code(exc)
        )
        raise
    queries = body.get("queries")
    asked_variants = isinstance(queries, list) and any(isinstance(query, dict) for query in queries)
    queue: asyncio.Queue = asyncio.Queue()
    run = await run_in_threadpool(
        partial(
            core.compute,
            context,
            queries,
            generation=body.get("generation"),
            purpose="filter" if asked_variants else "open",
            emit=direct_stream.sink(asyncio.get_running_loop(), queue),
            timing=timing,
            entered=entered,
            available=available,
        )
    )
    run.start()
    return direct_stream.response(run, queue, request)


def _prepared_gate(request: Request, ctx: DataContext, live: Any) -> None:
    from src.artifacts import prepared_numbers

    prepared_numbers.require_enabled()
    if (ctx.artifact.get("data_mode") or "none") != "viewer":
        raise ArtifactError("not_per_reader", 409, "only a report where each reader sees their own data has this")
    prepared_numbers.require_reader_presence(ctx.claims, ctx.user, request)
    live.require_person_session(ctx.artifact, ctx.user, request)


@router.get("/p/{share_id}/prepared", dependencies=[Depends(_require_host_scope)])
@read_once_per_request
def prepared_numbers_read(request: Request, ctx: DataContext = _DATA, live=_LIVE) -> Response:
    """The reader's own prepared numbers of this report, for their browser only.

    Answers only the reader's own signed-in browser session (a data token
    minted under their reader-host cookie, not a personal access token, an
    agent, a chat session, a view-as or a public link), and only after every
    check a kept result takes: access, the version's security check, the
    author's approval, certification, table and tool permissions and the
    binding. ``{prepared_at, expires_at, snapshots, refused}``, or
    ``{prepared_at: null}`` when nothing valid is kept.
    """
    from src.artifacts import prepared_numbers

    _prepared_gate(request, ctx, live)
    hold = _viewer_hold(ctx)
    if hold:
        from src.artifacts.code_review import hold_error

        raise hold_error(hold)
    taken = prepared_numbers.take(live, ctx.artifact, ctx.user)
    if taken is None:
        return _data_json({"prepared_at": None, "expires_at": None, "snapshots": {}, "refused": {}})
    snapshots: dict[str, Any] = {}
    refused: dict[str, Any] = {}
    for name, entry in (taken.get("results") or {}).items():
        snapshot = _served_snapshot(ctx, name, entry if isinstance(entry, dict) else None)
        capped = row_cap.refused_snapshot(snapshot) if snapshot is not None else None
        if snapshot is None or capped is not None or not isinstance(snapshot.get("rows"), list):
            refused[name] = _refusal(capped or _no_snapshot(ctx))
        else:
            snapshots[name] = snapshot
    return _data_json(
        {
            "prepared_at": taken["prepared_at"],
            "expires_at": taken["expires_at"],
            "snapshots": snapshots,
            "refused": refused,
        }
    )


@router.get("/p/{share_id}/prepared/state", dependencies=[Depends(_require_host_scope)])
@read_once_per_request
def prepared_numbers_state(request: Request, ctx: DataContext = _DATA, live=_LIVE) -> Response:
    """Whether this reader keeps their numbers of this report ready. Never a number."""
    from src.artifacts import prepared_numbers

    prepared_numbers.require_enabled()
    if prepared_numbers.reader_presence_refusal(ctx.claims, ctx.user, request) is not None:
        return _data_json({"available": False, "reason": "reader_only", "consent": False, "state": None})
    consent_url = f"/p/{quote(ctx.artifact['share_id'], safe='')}/prepared/consent"
    return _data_json(prepared_numbers.reader_host_state(live, ctx.artifact, ctx.user, consent_url))


def _prepared_consent_response(
    request: Request, ctx: ReaderContext, *, state: dict, done: bool = False, error: str | None = None
) -> Response:
    token = "" if done else mint_csrf(request)
    response = HTMLResponse(
        pages.prepared_numbers_consent_page(ctx.share_id, csrf_token=token, state=state, done=done, error=error)
    )
    if token:
        set_csrf_cookie(response, request, token)
    apply_chrome_headers(response)
    response.headers["content-security-policy"] = GATE_CSP
    response.headers["cross-origin-opener-policy"] = "same-origin"
    response.headers["cache-control"] = "private, no-store"
    _allow_own_form_origin(response)
    return response


def _prepared_consent_reader(ctx: ReaderContext) -> tuple[dict, dict]:
    from src.artifacts import prepared_numbers
    from src.repositories import users_repo

    prepared_numbers.require_enabled()
    if (ctx.artifact.get("data_mode") or "none") != "viewer" or not prepared_numbers.may_consent_on_reader_host(ctx):
        raise NotFound("no such page")
    user = users_repo().get_by_id(str(ctx.actor["id"])) if ctx.actor else None
    if user is None or not prepared_numbers.granted_reader(user, ctx.artifact):
        raise NotFound("no such page")
    from src.artifacts.code_review import reader_view

    return reader_view(ctx.artifact), user


@router.get("/p/{share_id}/prepared/consent", dependencies=[Depends(_require_host_scope)])
def prepared_numbers_consent(request: Request, ctx: ReaderContext = _READ, live=_LIVE) -> Response:
    """The trusted page where a reader switches Keep my numbers ready on or off.

    Rendered by the server outside the author's sandbox under the reader-host
    session; a GET changes nothing.
    """
    from src.artifacts import prepared_numbers

    artifact, user = _prepared_consent_reader(ctx)
    return _prepared_consent_response(request, ctx, state=prepared_numbers.state_of(live, artifact, str(user["id"])))


@router.post("/p/{share_id}/prepared/consent", dependencies=[Depends(_require_host_scope)])
def prepared_numbers_consent_choose(
    request: Request, csrf_token: str = Form(""), choice: str = Form(""), ctx: ReaderContext = _READ, live=_LIVE
) -> Response:
    """Store the reader's choice from the trusted page, with the page's CSRF token."""
    from src.artifacts import prepared_numbers

    artifact, user = _prepared_consent_reader(ctx)
    if not csrf_ok(request, csrf_token):
        return reader_error_response(request, 403, "This form expired. Open it again.")
    if choice not in ("on", "off"):
        return reader_error_response(request, 422, "Choose Keep my numbers ready or Stop.")
    error = None
    if choice == "on":
        try:
            prepared_numbers.give_consent(live, artifact, user, surface="consent_page")
        except ArtifactError as exc:
            error = exc.message
    else:
        prepared_numbers.withdraw(artifact, str(user["id"]), surface="consent_page")
    state = prepared_numbers.state_of(live, artifact, str(user["id"]))
    return _prepared_consent_response(request, ctx, state=state, done=error is None, error=error)


@read_once_per_request
def _viewer_progress_answer(request: Request, ctx: DataContext, live: Any, run_id: str, after: int) -> list[bytes]:
    from app.artifacts import viewer_refresh_runs

    hold = _viewer_hold(ctx)
    if hold:
        from src.artifacts.code_review import hold_error

        raise hold_error(hold)
    live.require_person_session(ctx.artifact, ctx.user, request)
    run = viewer_refresh_runs.find(run_id, ctx)
    run.saw(ctx.claims)
    run.touch()
    progress = run.progress(after)
    names = progress.pop("completed")
    served, refused = _served_split(ctx, live, names) if names else ({}, {})
    head = [(key, [_compact(value)]) for key, value in progress.items()]
    head += [("completed", [_compact(names)]), ("poll_after_ms", [_compact(viewer_refresh_runs.POLL_AFTER_MS)])]
    return _bounded_seed(live, head, served, refused)


@router.post("/p/{share_id}/data/auto-refresh", dependencies=[Depends(_require_host_scope)])
def data_auto_refresh(ctx: DataContext = _DATA, live=_LIVE) -> Response:
    """Refresh, when a reader opens the report, only the verified-metric entries whose owner allows it.

    Selects the head's metric entries whose pinned approval is current, whose
    metric's live policy has refresh-on-open on, and whose own snapshot is
    older than the artifact's refresh floor. Free-SQL entries and ineligible
    metric entries are never touched. ``202`` with the job id when a worker
    job was queued (one per artifact, deduplicated), ``200 {enqueued: false}``
    when nothing is due or the artifact is not in ``shared`` mode.
    """
    from src.artifacts.filtered_runs import require_governance

    require_governance()
    if (ctx.artifact.get("data_mode") or "none") != "shared":
        return _data_json({"enqueued": False})
    names = live.auto_refresh_candidates(ctx.artifact)
    if not names:
        return _data_json({"enqueued": False})
    job_id = live.enqueue_auto_refresh(ctx.artifact_id, ctx.user_id, names)
    log_safe(
        user_id=ctx.user_id,
        action="artifact.data.refresh",
        resource=f"artifact:{ctx.artifact['share_id']}",
        params={"job": job_id, "mode": "shared", "surface": "reader_host", "auto": True, "entries": len(names)},
    )
    from app.worker.kinds import _artifacts_refresh_lease_ttl_s

    return _data_json(
        {
            "enqueued": True,
            "job_id": job_id,
            "generation": live.data_repo.latest_generation(ctx.artifact_id),
            "max_wait_s": _artifacts_refresh_lease_ttl_s(),
        },
        status_code=202,
    )


def filtered_runs_dependency(live=_LIVE):
    from src.artifacts.filtered_runs import FilteredRuns

    return FilteredRuns(live)


_RUNS = Depends(filtered_runs_dependency)


def _run_result_url(ctx: DataContext, name: str, run_key: str) -> str:
    return f"/p/{ctx.artifact['share_id']}/data/{quote(name, safe='')}/runs/{run_key}"


@router.post("/p/{share_id}/data/{name}/runs", dependencies=[Depends(_require_host_scope)])
async def data_filtered_run(request: Request, name: str, ctx: DataContext = _DATA, runs=_RUNS) -> Response:
    """Run a verified-metric entry with the reader's own filters, or a sql entry with the reader's own parameters.

    Body `{filters?, time_range?}` for a metric entry, `{params}` for a sql entry that declares parameters. `200` with the result when an identical
    run is cached, `202 {run_key, result_url}` when it was queued (`shared`)
    or is already in flight; `viewer` mode runs inline as the reader. Every
    filter must be one the entry, the approved contract and the metric
    owner's live policy all allow.
    """
    from starlette.concurrency import run_in_threadpool

    body = await _json_body(request)
    if view_as_refresh_refused(ctx.artifact, ctx.claims) and not render_bound(ctx.claims):
        raise ArtifactError("view_as_read_only", 403, "a view-as session on a shared report cannot run filters")
    hold = _viewer_hold(ctx)
    if hold:
        from src.artifacts.code_review import hold_error

        raise hold_error(hold)
    status, payload, plan = await run_in_threadpool(
        runs.admit,
        ctx.artifact,
        name,
        body.get("filters"),
        body.get("time_range"),
        viewer=ctx.user,
        requested_by=ctx.user_id,
        http_request=request,
        raw_params=body.get("params"),
        reader=ctx.reader,
    )
    log_safe(
        user_id=ctx.user_id,
        action="artifact.data.filtered_run",
        resource=f"artifact:{ctx.artifact['share_id']}",
        params={
            "query": name,
            "filter_keys": list(plan.filter_keys),
            "time_range": plan.used_range,
            "param_names": list(plan.param_names),
            "run_key": plan.run_key,
            "status": payload["status"],
            "surface": "reader_host",
        },
    )
    return _data_json({**payload, "result_url": _run_result_url(ctx, name, plan.run_key)}, status_code=status)


@router.get("/p/{share_id}/data/{name}/runs/{run_key}", dependencies=[Depends(_require_host_scope)])
def data_filtered_run_result(
    request: Request, name: str, run_key: str, ctx: DataContext = _DATA, runs=_RUNS
) -> Response:
    """One filtered run's state and, when ready, its rows and verification projection."""
    hold = _viewer_hold(ctx)
    if hold:
        from src.artifacts.code_review import hold_error

        raise hold_error(hold)
    payload = runs.result(ctx.artifact, name, run_key, viewer=ctx.user, http_request=request, reader=ctx.reader)
    return _data_json(
        {**payload, "result_url": _run_result_url(ctx, name, run_key)},
        status_code=202 if payload["status"] == "running" else 200,
    )


NUMBERS_ROW_LIMIT = 20
NUMBERS_COLUMN_LIMIT = 8


def _pending_item(query: Any, mode: str) -> dict:
    return {
        "name": query.name,
        "columns": [],
        "rows": [],
        "total_rows": 0,
        "pending": True,
        "mode": mode,
        "verification": verified_metrics.unavailable(query, datetime.now(UTC)),
    }


def _numbers_item(live: Any, ctx: ReaderContext, query: Any) -> dict:
    from src.artifacts import certified_entries
    from src.source_access.refusals import SourceAccessRefusal

    artifact = ctx.artifact
    mode = artifact.get("data_mode") or "none"
    item: dict[str, Any] = {"name": query.name, "columns": [], "rows": [], "total_rows": 0, "mode": mode}
    try:
        snapshot = live.snapshot(artifact, query.name, viewer=ctx.user if mode == "viewer" else None)
    except (ArtifactError, SourceAccessRefusal) as exc:
        message = exc.message if isinstance(exc, ArtifactError) else "these numbers cannot be shown to you"
        item["error"] = message
        item["verification"] = verified_metrics.unavailable(query, datetime.now(UTC))
        return item
    from app.artifacts.reader_auth import bound_reader
    from src.artifacts.data_approvals import result_closed

    if snapshot is None or result_closed(
        artifact,
        bound_reader(ctx.user, ctx.binding, view_as=ctx.read_only),
        query.name,
        snapshot.get("generation"),
    ):
        return _pending_item(query, mode)
    item["verification"] = snapshot["verification"]
    item["error"] = snapshot.get("last_error")
    item["inputs_off"] = certified_entries.inputs_off(query)
    item["input_refused"] = (
        bool(item["error"]) and not snapshot.get("attempt") and certified_entries.reads_inputs(query)
    )
    item["refreshed_at"] = snapshot.get("refreshed_at")
    columns = list(snapshot.get("columns") or [])[:NUMBERS_COLUMN_LIMIT]
    rows = snapshot.get("rows") or []
    item["columns"] = [c.get("name") if isinstance(c, dict) else c for c in columns]
    item["rows"] = [list(row)[:NUMBERS_COLUMN_LIMIT] for row in rows[:NUMBERS_ROW_LIMIT]]
    item["total_rows"] = len(rows)
    metric_id = item["verification"].get("metric_id")
    origin = main_origin()
    if metric_id and origin:
        item["metric_href"] = f"{origin}/metric-catalog/{quote(str(metric_id), safe='/')}"
    item["detail"] = live.verification_detail(artifact, query.name, ctx.user, item["verification"].get("result_id"))
    return item


def _held_items(live: Any, artifact: dict, message: str) -> list[dict]:
    return [
        {
            "name": query.name,
            "columns": [],
            "rows": [],
            "total_rows": 0,
            "mode": "viewer",
            "error": message,
            "verification": verified_metrics.unavailable(query, datetime.now(UTC)),
        }
        for query in live.manifest(artifact).queries
    ]


def _viewer_result_item(live: Any, runs: Any, ctx: ReaderContext, request: Request, result_id: str) -> dict:
    from src.source_access.refusals import SourceAccessRefusal

    unavailable = {
        "name": "result",
        "columns": [],
        "rows": [],
        "total_rows": 0,
        "mode": "viewer",
        "error": "no such result, or it is not available to you",
        "verification": verified_metrics.unavailable(None, datetime.now(UTC)),
    }
    try:
        held = live.viewer_inspection_gate(ctx.artifact, ctx.user, request)
        if held is not None:
            return {**unavailable, "error": held}
        found = live.get_viewer_result(ctx.artifact, result_id, ctx.user, http_request=request)
    except SourceAccessRefusal:
        return unavailable
    except ArtifactError:
        return runs.viewer_numbers_item(ctx.artifact, result_id, ctx.user) or unavailable
    query = live.manifest(ctx.artifact).get(str(found["query"]))
    item = {
        **unavailable,
        "name": str(found["query"]),
        "verification": verified_metrics.unavailable(query, datetime.now(UTC)),
    }
    if found["state"] != "ready":
        item["error"] = found["reason"]
        return item
    evidence = found.get("evidence")
    item["verification"] = verified_metrics.evaluate(
        query,
        mode="viewer",
        row={"evidence": evidence, "result_id": result_id, "truncated": found.get("truncated")},
        has_object=True,
        now=datetime.now(UTC),
    )
    item["error"] = None
    item["exact"] = True
    item["refreshed_at"] = found.get("computed_at")
    if verified_metrics.withholds_rows(item["verification"]):
        item["error"] = item["verification"]["reason"]
        return item
    columns = list(found.get("columns") or [])[:NUMBERS_COLUMN_LIMIT]
    rows = found.get("rows") or []
    item["columns"] = [c.get("name") if isinstance(c, dict) else c for c in columns]
    item["rows"] = [list(row)[:NUMBERS_COLUMN_LIMIT] for row in rows[:NUMBERS_ROW_LIMIT]]
    item["total_rows"] = len(rows)
    metric_id = item["verification"].get("metric_id")
    origin = main_origin()
    if metric_id and origin:
        item["metric_href"] = f"{origin}/metric-catalog/{quote(str(metric_id), safe='/')}"
    item["detail"] = live.evidence_detail(evidence, ctx.user)
    return item


def _viewer_numbers(live: Any, runs: Any, ctx: ReaderContext, request: Request, result_id: str | None) -> list[dict]:
    if result_id:
        return [_viewer_result_item(live, runs, ctx, request, result_id)]
    artifact = ctx.artifact
    if _direct_open_offered_for(artifact, live):
        return _held_items(live, artifact, DIRECT_NUMBERS_UNAVAILABLE)
    from src.source_access.refusals import SourceAccessRefusal

    try:
        held = live.viewer_inspection_gate(artifact, ctx.user, request)
    except (ArtifactError, SourceAccessRefusal):
        held = "these numbers cannot be shown to you"
    if held is not None:
        return _held_items(live, artifact, held)
    return [_numbers_item(live, ctx, query) for query in live.manifest(artifact).queries]


@router.get("/p/{share_id}/numbers", dependencies=[Depends(_require_host_scope)])
@read_once_per_request
def numbers(
    request: Request,
    ctx: ReaderContext = _READ,
    live=_LIVE,
    runs=_RUNS,
    result: str | None = Query(default=None, min_length=1, max_length=64),
) -> Response:
    """The trusted inspection page for verified numbers (Agnes-rendered, no author content).

    Needs a signed-in reader session: an anonymous caller, and the data
    token the document's own script holds, are refused. SQL and the tables it
    read are shown only to a reader who may read every one of those tables."""
    from app.artifacts.reader_auth import bound_reader
    from app.instance_config import get_instance_brand_short, get_metric_governance_enabled
    from src.artifacts.audience import require_audience

    if not get_metric_governance_enabled():
        raise ArtifactError("not_found", 404, "no such page")
    headers = request.headers
    if (
        headers.get("sec-fetch-mode") != "navigate"
        or headers.get("sec-fetch-dest") != "document"
        or "origin" in headers
    ):
        raise ArtifactError("navigation_required", 403, "open this page from the document menu; scripts cannot read it")
    if ctx.actor is None or ctx.user is None:
        raise ArtifactError(
            "sign_in_required", 403, f"sign in to this {get_instance_brand_short()} instance to check the numbers"
        )
    artifact = ctx.artifact
    items: list[dict] = []
    data_mode = artifact.get("data_mode") or "none"
    if data_mode == "shared":
        reader = bound_reader(ctx.user, ctx.binding, view_as=ctx.read_only)
        require_audience(artifact, reader=reader)
        if result:
            items = [runs.numbers_item(artifact, result, ctx.user, disclosed_to=reader)]
        else:
            items = [_numbers_item(live, ctx, query) for query in live.manifest(artifact).queries]
    elif data_mode == "viewer":
        items = _viewer_numbers(live, runs, ctx, request, result)
    for item in items:
        item.setdefault("mode", data_mode)
        if result:
            item["result_id"] = result
    response = HTMLResponse(
        pages.numbers_page(
            ctx.share_id,
            str(artifact["title"]),
            items,
            base_url=_host_origin(),
            brand=get_instance_brand_short(),
            request={
                "origin": main_origin(),
                "artifact_id": artifact["id"],
                "version": artifact.get("head_version"),
            },
        ),
    )
    apply_chrome_headers(response)
    response.headers["cache-control"] = "private, no-store"
    return response


@router.get("/p/{share_id}/actions/{action_id}", dependencies=[Depends(_require_host_scope)])
def open_action(request: Request, action_id: str, ctx: ReaderContext = _READ) -> Response:
    """Sends the reader to the trusted action page on the main site; the document only ever links here."""
    from src.artifacts import actions

    if not actions.enabled() or not re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", action_id) or not main_origin():
        raise ArtifactError("not_found", 404, "no such page")
    target = f"{main_origin()}/artifacts/{quote(str(ctx.artifact['id']), safe='')}/actions/{action_id}"
    results = [
        (key, value)
        for key, value in request.query_params.multi_items()
        if re.fullmatch(r"r\.[A-Za-z_][A-Za-z0-9_]{0,31}", key) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value)
    ][:16]
    served = request.query_params.get("v", "")
    if re.fullmatch(r"\d{1,9}", served):
        results.append(("v", served))
    if results:
        target += "?" + "&".join(f"{quote(key, safe='.')}={quote(value, safe='')}" for key, value in results)
    response = RedirectResponse(target, status_code=303)
    response.headers["cache-control"] = "private, no-store"
    response.headers["referrer-policy"] = "no-referrer"
    return response


# ---------------------------------------------------------------------------
# unlock
# ---------------------------------------------------------------------------


@router.post("/p/{share_id}/unlock", dependencies=[Depends(_require_host_scope)])
def unlock(
    request: Request,
    share_id: str,
    password: str = Form(""),
    csrf_token: str = Form(""),
    next_path: str = Query("", alias="next"),
    next_form: str = Form("", alias="next"),
) -> Response:
    """Exchange the password for a ``pub_unlock_<share_id>`` cookie (spec §8.3).

    Three defences stack here, because this is the one route that lets an
    anonymous caller guess a secret:

    * ``30/hour`` per trusted client IP and a per-ARTIFACT hourly counter
      capped at 500 in the exact-under-concurrency ``artifact_counters``
      table — rotating source addresses walk past the IP limit but not past
      this one. Both are charged by
      :func:`app.artifacts.reader_auth.charge_password_attempt`, the same
      budget the ``X-Artifact-Password`` header draws on;
    * the double-submit CSRF token plus this host's exact ``Origin``, so
      another site — a sibling sub-domain included — cannot make a reader's
      browser unlock an artifact (and thereby plant a cookie) for them.

    The cookie carries the CURRENT ``password_epoch``: a password change or a
    link rotation invalidates every cookie already issued, with no revocation
    bookkeeping.
    """
    from app.artifacts.reader_auth import charge_password_attempt, origin_allowed
    from src.repositories import artifacts_repo

    # The one reader-host write that does not pass through
    # ``resolve_reader_context`` — apply its Origin rule here too (spec
    # §8.1, §21.7; review N-1), so the invariant has one meaning. A browser
    # form: the Origin must be present and exactly this host's (the gate page
    # sets ``Referrer-Policy: same-origin`` so the browser sends it).
    if not origin_allowed(request):
        raise HTTPException(status_code=403, detail={"error": "origin_not_allowed"})

    response: Response
    if not csrf_ok(request, csrf_token or request.headers.get("x-csrf-token", "")):
        if "text/html" in (request.headers.get("accept") or "").lower():
            request.state.artifact_unlock_next = _unlock_return_path(next_form or next_path, share_id)
            raise PasswordChallenge(share_id=share_id, error="That took too long. Enter the password again.")
        response = JSONResponse({"error": "csrf_failed"}, status_code=403)
        apply_chrome_headers(response)
        return response

    artifact = artifacts_repo().get_by_share_id(share_id)
    if artifact is None or artifact.get("status") == "trashed":
        raise NotFound("no such artifact")

    charge_password_attempt(request, str(artifact["id"]))

    destination = _unlock_return_path(next_form or next_path, share_id) or f"/p/{share_id}"
    request.state.artifact_unlock_next = destination

    if not password_active(artifact):
        # Not locked at all (no password, or one left inert on an
        # instance artifact): nothing to unlock, and saying so is not a leak —
        # /meta already reports `protected`.
        response = RedirectResponse(_with_passage(request, destination, share_id), status_code=303)
        _spend_passage(response, request)
        apply_chrome_headers(response)
        return response

    if not verify_secret(str(artifact["password_hash"]), password):
        # A failed guess is deliberately NOT audited: this surface is
        # anonymous by design, so the row would be attributable to nobody,
        # and one per wrong guess is the flood spec §17 warns about. The two
        # rate limits above are what bound guessing. See the posture entry in
        # src/audit_posture.py.
        raise PasswordChallenge(share_id=share_id, error="That password was not accepted.")

    epoch = int(artifact.get("password_epoch") or 0)
    response = RedirectResponse(_with_passage(request, destination, share_id), status_code=303)
    # Path=/ (a __Host- cookie may carry no other path); the name is per share,
    # so several unlocked artifacts still coexist.
    set_reader_cookie(
        response,
        request,
        unlock_cookie_name(share_id),
        mint_unlock_cookie(share_id, epoch),
        max_age=DEFAULT_COOKIE_TTL_SECONDS,
        httponly=True,
        samesite="lax",
    )
    set_reader_cookie(
        response,
        request,
        viewer_links.UNLOCKED_COOKIE,
        viewer_links.stay_mark(share_id),
        max_age=viewer_links.UNLOCKED_COOKIE_MAX_AGE,
        httponly=True,
        samesite="lax",
    )
    _spend_passage(response, request)
    apply_chrome_headers(response)
    log_safe(
        user_id=None,
        action="artifact.unlock",
        resource=f"artifact:{share_id}",
        params={"surface": "reader_host"},
    )
    return response


async def _report_body(request: Request) -> bytes | None:
    declared = request.headers.get("content-length") or ""
    if declared.isdigit() and int(declared) > engagement.REPORT_MAX_BYTES:
        return None
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > engagement.REPORT_MAX_BYTES:
            return None
        body.extend(chunk)
    return bytes(body)


def _under_limit(limit: str, scope: str, *identifiers: str) -> bool:
    from app.auth.rate_limit import limiter

    if not limiter.enabled:
        return True
    from limits import parse

    return bool(limiter.limiter.hit(parse(limit), scope, *identifiers))


def _ingress_allowed(request: Request) -> bool:
    from app.auth.rate_limit import _client_ip_key

    return _under_limit(engagement.INGRESS_RATE_LIMIT, "artifact-engagement-ingress", _client_ip_key(request))


def _report_allowed(request: Request, body: bytes) -> bool:
    visit_id = engagement.named_visit_id(body)
    if visit_id is not None:
        return _under_limit(engagement.NAMED_REPORT_RATE_LIMIT, "artifact-engagement-named", visit_id)
    from app.auth.rate_limit import _client_ip_key

    return _under_limit(engagement.IP_RATE_LIMIT, "artifact-engagement", _client_ip_key(request))


@router.post("/p/{share_id}/engagement", dependencies=[Depends(_require_host_scope)])
async def engagement_report(request: Request, share_id: str) -> Response:
    """One reader-script report (ART-5's narrow exception).

    Authority is the purpose-only token in the body and nothing else: no
    cookie is read, ``Origin: null`` is expected, and ``origin_allowed`` is
    not consulted. Always ``204`` with no body, so a rejected write tells
    author code nothing.
    """
    try:
        if await asyncio.to_thread(_ingress_allowed, request):
            body = await _report_body(request)
            if body is not None and await asyncio.to_thread(_report_allowed, request, body):
                await asyncio.to_thread(engagement.accept_report, share_id, body)
    except Exception:
        log.debug("engagement report dropped for share=%s", share_id, exc_info=True)
    response = Response(status_code=204)
    apply_chrome_headers(response)
    return response


def _presence_json(payload: dict, status_code: int = 200) -> Response:
    response = JSONResponse(payload, status_code=status_code)
    apply_chrome_headers(response)
    response.headers["cache-control"] = "private, no-store"
    return response


def _presence_reader(request: Request, share_id: str):
    from app.artifacts import presence

    return presence.verify(request.headers.get("authorization") or "", share_id)


class ReaderSimilarSectionsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quote: str = Field(min_length=1, max_length=1000)
    revision: int = Field(ge=1, le=1_000_000_000)


@router.post("/p/{share_id}/similar", dependencies=[Depends(_require_host_scope)])
def reader_similar_sections(request: Request, share_id: str, payload: ReaderSimilarSectionsRequest) -> Response:
    """Sections of other artifacts similar to the section holding the quoted passage.

    Authority is the purpose-only similar-sections token in ``Authorization``
    and nothing else; no cookie is read. Every access rule and the
    ``better_search`` switch are re-taken here.
    """
    from app.artifacts import similar

    try:
        reader = similar.verify(request.headers.get("authorization") or "", share_id)
    except similar.SimilarRefused as refused:
        return _presence_json({"error": refused.error}, refused.status)
    if not _under_limit(similar.RATE_LIMIT, "artifact-similar-sections", reader.user_id):
        return _presence_json({"error": "rate_limited"}, 429)
    body = similar.results(reader, payload.quote, payload.revision)
    log_safe(
        user_id=reader.user_id,
        action="artifact.read",
        resource=f"artifact:{reader.artifact['id']}",
        params={"route": "similar_sections", "status": body["status"], "results": len(body["data"])},
    )
    return _presence_json(body)


@router.post("/p/{share_id}/presence/ticket", dependencies=[Depends(_require_host_scope)])
def presence_ticket(request: Request, share_id: str) -> Response:
    """Trade a live-cursor token for a one-shot socket ticket and a fresh token.

    Authority is the purpose-only presence token in ``Authorization`` and
    nothing else; no cookie is read. Every access rule is re-taken here.
    """
    from app.artifacts import presence

    try:
        reader = _presence_reader(request, share_id)
        if not _under_limit(presence.TICKET_RATE_LIMIT, "artifact-presence-ticket", reader.user_id):
            return _presence_json({"error": "rate_limited"}, 429)
        return _presence_json(presence.issue_ticket(reader))
    except presence.PresenceRefused as refused:
        return _presence_json({"error": refused.error}, refused.status)


@router.post("/p/{share_id}/presence/visibility", dependencies=[Depends(_require_host_scope)])
async def presence_visibility(request: Request, share_id: str) -> Response:
    """Store whether this reader's cursor and name are shown to other readers."""
    from app.artifacts import presence

    try:
        reader = await asyncio.to_thread(_presence_reader, request, share_id)
    except presence.PresenceRefused as refused:
        return _presence_json({"error": refused.error}, refused.status)
    body = await _json_body(request)
    value = body.get("visibility")
    if value == "visible":
        return _presence_json({"error": "consent_required", "choice": presence.choice_path(share_id)}, 403)
    if value not in presence.TOKEN_VISIBILITIES:
        return _presence_json({"error": "invalid_visibility"}, 422)
    if not await asyncio.to_thread(
        _under_limit, presence.TICKET_RATE_LIMIT, "artifact-presence-visibility", reader.user_id
    ):
        return _presence_json({"error": "rate_limited"}, 429)
    if await asyncio.to_thread(presence.visibility_of, reader.user_id) == value:
        return _presence_json({"visibility": value})
    stored = await asyncio.to_thread(presence.set_visibility, reader.user_id, value)
    log_safe(
        user_id=reader.user_id,
        action="user.artifact_live_cursors.update",
        resource=f"user:{reader.user_id}",
        params={"visibility": stored},
    )
    return _presence_json({"visibility": stored})


def _choice_response(request: Request, ctx: ReaderContext, *, done: bool = False) -> Response:
    from app.artifacts import presence

    token = "" if done else mint_csrf(request)
    current = presence.visibility_of(str(ctx.actor["id"])) if ctx.actor else "unset"
    response = HTMLResponse(
        pages.presence_choice_page(
            ctx.share_id,
            csrf_token=token,
            current=current,
            done=done,
        )
    )
    if token:
        set_csrf_cookie(response, request, token)
    apply_chrome_headers(response)
    response.headers["content-security-policy"] = GATE_CSP
    response.headers["cross-origin-opener-policy"] = "same-origin"
    response.headers["cache-control"] = "private, no-store"
    _allow_own_form_origin(response)
    return response


@router.get("/p/{share_id}/presence/choice", dependencies=[Depends(_require_host_scope)])
def presence_choice(request: Request, ctx: ReaderContext = _READ) -> Response:
    """The trusted page where a reader chooses whether others see their cursor.

    Rendered by Agnes outside the author's sandbox; the only way to become
    visible. A GET changes nothing.
    """
    from app.artifacts import presence

    if not presence.may_choose(ctx):
        raise NotFound("no such page")
    return _choice_response(request, ctx)


@router.post("/p/{share_id}/presence/choice", dependencies=[Depends(_require_host_scope)])
def presence_choose(
    request: Request, csrf_token: str = Form(""), visibility: str = Form(""), ctx: ReaderContext = _READ
) -> Response:
    """Store the reader's choice from the trusted page and tell their open sockets."""
    from app.artifacts import presence

    if not presence.may_choose(ctx):
        raise NotFound("no such page")
    if not csrf_ok(request, csrf_token):
        return reader_error_response(request, 403, "This form expired. Open it again.")
    if visibility not in presence.SETTABLE_VISIBILITIES:
        return reader_error_response(request, 422, "Choose Show my cursor or Hide my cursor.")
    user_id = str(ctx.actor["id"]) if ctx.actor else ""
    stored = presence.set_visibility(user_id, visibility)
    log_safe(
        user_id=user_id,
        action="user.artifact_live_cursors.update",
        resource=f"user:{user_id}",
        params={"visibility": stored, "surface": "choice_page"},
    )
    return _choice_response(request, ctx, done=True)


@router.websocket("/p/{share_id}/presence/ws", dependencies=[Depends(_require_host_scope)])
async def presence_socket(ws: WebSocket, share_id: str) -> None:
    from app.artifacts import presence, presence_hub

    if not artifacts_enabled() or not presence.switch_on():
        await ws.accept()
        await ws.close(code=presence_hub.CLOSE_GONE, reason="off")
        return
    await presence_hub.serve(ws, share_id)


# ---------------------------------------------------------------------------
# design systems (the public gallery + the machine endpoints)
# ---------------------------------------------------------------------------


def _design_bundle(ref: str, number: int | None) -> tuple[dict, dict, dict]:
    from src.artifacts.page_design import load_version
    from src.repositories import design_systems_repo

    return load_version(design_systems_repo(), _service().store, ref, number)


def _token_sets(bundle: dict):
    from src.artifacts.page_design import token_sets

    return token_sets(bundle)


def _design_systems_cursor(cursor: str | None) -> tuple[datetime, str] | None:
    from app.cursor import decode_key_cursor, raise_invalid_cursor

    if cursor is None:
        return None
    try:
        if not cursor or len(cursor) > 512:
            raise ValueError("malformed cursor")
        key = decode_key_cursor(cursor, parts=3)
        if key is None:
            raise ValueError("malformed cursor")
        scope, updated_at, row_id = key
        if scope != "/ds" or not re.fullmatch(r"ds_[A-Za-z0-9_-]{1,200}", row_id):
            raise ValueError("malformed cursor")
        timestamp = datetime.fromisoformat(updated_at)
        if timestamp.tzinfo is None:
            raise ValueError("malformed cursor")
        return timestamp.astimezone(UTC), row_id
    except (ValueError, OverflowError):
        raise_invalid_cursor()


@router.get("/ds", dependencies=[Depends(_require_host_scope)])
def design_systems(format: str = "html", cursor: str | None = None) -> Response:
    """The public design-system gallery (spec §12): a page, or its JSON twin.

    Public on the host, as the Hub had it: a design system is brand
    presentation, and the gallery is what makes "publish in the corporate
    design" a thing an agent can discover rather than be told.
    """
    from app.api.design_systems import head_preview
    from app.cursor import encode_key_cursor
    from src.repositories import design_systems_repo

    after = _design_systems_cursor(cursor)
    found = design_systems_repo().list_by_updated_at(after=after, limit=201)
    next_cursor = None
    if len(found) > 200:
        last = found[199]
        next_cursor = encode_key_cursor(["/ds", last["updated_at"].isoformat(), last["id"]])
    rows = []
    for meta in found[:200]:
        row = {
            "id": meta["id"],
            "slug": meta["slug"],
            "name": meta["name"],
            "description": meta.get("description"),
            "head_version": meta.get("head_version"),
            "updated_at": str(meta.get("updated_at") or ""),
            "forked_from": meta.get("forked_from"),
        }
        preview = head_preview(meta)
        if preview and preview["swatches"]:
            row["swatches"] = preview["swatches"]
        rows.append(row)

    if format == "json":
        response: Response = JSONResponse({"design_systems": rows, "next_cursor": next_cursor})
    else:
        next_url = f"/ds?{urlencode({'cursor': next_cursor})}" if next_cursor else None
        response = HTMLResponse(
            pages.design_systems_page(
                rows, base_url=_host_origin(), next_url=next_url, is_continuation=after is not None
            )
        )
    apply_chrome_headers(response)
    return response


@router.get("/ds/{ref}", dependencies=[Depends(_require_host_scope)])
def design_system(ref: str, v: int | None = None) -> Response:
    """One design system's live style guide, inside a sandboxed iframe."""
    # `_render_markdown_body` is the fragment renderer the builder already
    # uses; the style guide needs exactly that for a design system's
    # guidance Markdown. Reached privately rather than promoted to
    # `builder.__all__`, because that module belongs to another task in
    # this build and a one-line export is not worth a cross-task edit.
    from src.artifacts.builder import _render_markdown_body
    from src.artifacts.designkit import style_guide_html
    from src.repositories import design_systems_repo

    meta, version, bundle = _design_bundle(ref, v)
    base, dark = _token_sets(bundle)
    guide = style_guide_html(
        {"name": meta["name"], "slug": meta["slug"], "owner": {}},
        {"version": version["number"], "created_at": str(version.get("created_at") or "")},
        bundle,
        base,
        dark,
        chartjs_url="/_static/chart.umd.min.js",
        mermaid_url="/_static/mermaid.min.js",
        render_markdown=_render_markdown_body,
    )
    numbers = [row["number"] for row in design_systems_repo().list_versions(meta["id"])]
    response = HTMLResponse(pages.design_system_page(meta, numbers, version["number"], guide))
    apply_chrome_headers(response)
    return response


@router.get("/ds/{ref}/versions", dependencies=[Depends(_require_host_scope)])
def design_system_versions(ref: str) -> Response:
    from src.repositories import design_systems_repo

    repo = design_systems_repo()
    meta = repo.get(ref)
    if meta is None:
        raise NotFound("no such design system")
    rows = [
        {
            "number": row["number"],
            "bundle_bytes": row.get("bundle_bytes"),
            "created_at": str(row.get("created_at") or ""),
        }
        for row in repo.list_versions(meta["id"])
    ]
    response = JSONResponse(
        {"id": meta["id"], "slug": meta["slug"], "head_version": meta.get("head_version"), "versions": rows}
    )
    apply_chrome_headers(response)
    return response


@router.get("/ds/{ref}/bundle", dependencies=[Depends(_require_host_scope)])
def design_system_bundle(ref: str, v: int | None = None) -> Response:
    _meta, _version, bundle = _design_bundle(ref, v)
    response = JSONResponse(bundle)
    apply_chrome_headers(response)
    return response


@router.get("/ds/{ref}/tokens", dependencies=[Depends(_require_host_scope)])
def design_system_tokens(ref: str, v: int | None = None) -> Response:
    _meta, _version, bundle = _design_bundle(ref, v)
    response = JSONResponse({"tokens": bundle.get("tokens") or {}, "modes": bundle.get("modes") or {}})
    apply_chrome_headers(response)
    return response


def _design_version_missing(ref: str, number: int | None) -> bool:
    from src.repositories import design_systems_repo

    repo = design_systems_repo()
    meta = repo.get(ref)
    if meta is None:
        return True
    selected = number if number is not None else meta.get("head_version")
    return selected is None or repo.get_version(meta["id"], int(selected)) is None


def _fallback_sheet(mode: str) -> str | None:
    from app.api.design_systems import load_example_design_systems
    from src.artifacts.page_design import fallback_css

    examples = {example["slug"]: example for example in load_example_design_systems()}
    example = examples.get("software-manual") or next(iter(examples.values()), None)
    return fallback_css(example["bundle"], mode) if example else None


def _fallback_design_css(mode: str) -> Response:
    sheet = _fallback_sheet(mode)
    if sheet is None:
        raise NotFound("no such design system")
    response = PlainTextResponse(sheet, media_type="text/css; charset=utf-8")
    apply_chrome_headers(response)
    response.headers["cache-control"] = "no-store"
    return response


@router.get("/ds/{ref}/css", dependencies=[Depends(_require_host_scope)])
def design_system_css(ref: str, v: int | None = None, mode: str = "all") -> Response:
    """The token stylesheet plus the stable ``--ds-*`` alias layer.

    Two sheets in one response on purpose: a document that links this can be
    re-skinned by swapping in another system's ``/css``, which only works
    while every rule goes through the alias layer rather than naming one
    system's own token variables.
    """
    from src.artifacts.designkit import role_css_vars
    from src.artifacts.tokens import to_css

    if mode not in ("all", "light", "dark"):
        raise ArtifactError("invalid_mode", 400, "mode must be all, light or dark")
    if _design_version_missing(ref, v):
        return _fallback_design_css(mode)
    _meta, _version, bundle = _design_bundle(ref, v)
    base, dark = _token_sets(bundle)
    try:
        sheet = to_css(base, dark, mode=mode)  # type: ignore[arg-type]
    except ValueError as exc:
        raise NotFound("this design system has no dark mode") from exc
    aliases = role_css_vars(bundle, base)
    response = PlainTextResponse("\n".join(p for p in (sheet, aliases) if p), media_type="text/css; charset=utf-8")
    apply_chrome_headers(response)
    return response


@router.get("/ds/{ref}/starter", dependencies=[Depends(_require_host_scope)])
def design_system_starter(ref: str, v: int | None = None) -> Response:
    """The empty on-brand document an agent fills in.

    Served as ``text/plain``: it is a TEMPLATE for a caller to complete, and
    handing a browser an HTML document assembled from a design system's
    components is a content response this route has no business being.
    """
    from src.artifacts.designkit import starter_html

    _meta, _version, bundle = _design_bundle(ref, v)
    base, dark = _token_sets(bundle)
    body = starter_html(
        bundle, base, dark, chartjs_url="/_static/chart.umd.min.js", mermaid_url="/_static/mermaid.min.js"
    )
    response = PlainTextResponse(body, media_type="text/plain; charset=utf-8")
    apply_chrome_headers(response)
    return response


@router.get("/ds/{ref}/guidance", dependencies=[Depends(_require_host_scope)])
def design_system_guidance(ref: str, v: int | None = None) -> Response:
    _meta, _version, bundle = _design_bundle(ref, v)
    response = PlainTextResponse(str(bundle.get("guidance") or ""), media_type="text/markdown; charset=utf-8")
    apply_chrome_headers(response)
    return response


# ---------------------------------------------------------------------------
# content marking (see `_content_route`)
# ---------------------------------------------------------------------------


def _mark_content_routes() -> None:
    for route in router.routes:
        if isinstance(route, APIRoute):
            # `setattr` rather than an attribute assignment: `APIRoute` has
            # no such field, and stamping it is the point -- the header test
            # reads it back off the registered route.
            marked = getattr(route, "endpoint", None) in _CONTENT_ENDPOINTS
            setattr(route, "artifact_content", marked)  # noqa: B010


_mark_content_routes()


__all__ = ["router"]
