"""The publications host's reader router — spec §8, the security-critical half.

Everything here answers on a SECOND hostname (``publications.host``), which
:class:`app.artifacts.host_middleware.PublicationsHostMiddleware` rewrites
onto the internal prefix ``/_pub``. Two consequences shape the whole module:

* **``/_pub`` is not a public URL.** Every route depends on
  :func:`_require_host_scope`, which answers ``404`` unless the middleware
  tagged the scope. A caller who types the prefix on the main origin gets
  nothing — the prefix is plumbing, never a second door into the reader.
* **The host holds no main-origin session.** Identity comes from
  ``app/artifacts/reader_auth.py`` (viewer cookie, PAT, guest invitation)
  and never from ``access_token``. See that module's docstring.

Response headers are the other half of the contract. Routes that carry AUTHOR
content are decorated with :func:`_content_route` and stamp
:func:`app.artifacts.headers.apply_content_headers`; everything else is
Agnes-authored chrome or JSON and stamps ``apply_chrome_headers``.
``tests/test_publications_headers.py`` walks the router and fails if a content
route is not marked, or a marked route does not carry the set — so the
decorator is a declaration with teeth, not a comment.

Streaming discipline: a head document can be 30 MiB, so it is streamed out of
the object store rather than buffered. The store's iterator is synchronous, so
each chunk crosses into a worker thread (``asyncio.to_thread``) and the whole
stream holds one slot of a per-process semaphore
(``publications.limits.max_concurrent_streams``) — without it, N concurrent
readers of large publications are N × 30 MiB of resident buffers and N blocked
threads. A client disconnect cancels the generator, whose ``finally`` closes
the store iterator; leaking those is how a process runs out of sockets.
"""

from __future__ import annotations

import asyncio
import html as html_mod
import json
import logging
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.encoders import jsonable_encoder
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

from app.artifacts import pages
from app.artifacts.headers import (
    DESCRIBED_BY_LINK,
    GATE_CSP,
    apply_chrome_headers,
    apply_content_headers,
    apply_embed_headers,
    apply_static_headers,
    asset_origin_for,
    embed_csp,
    embed_gate_csp,
    main_origin,
)
from app.artifacts.host_middleware import INTERNAL_PREFIX
from app.artifacts.reader_auth import (
    HANDOFF_NONCE_COOKIE,
    HANDOFF_NONCE_TTL_SECONDS,
    VIEWER_COOKIE,
    DataContext,
    HandoffRequired,
    HandoffUnavailable,
    OriginRefused,
    PasswordChallenge,
    ReaderContext,
    csrf_ok,
    mint_csrf,
    mint_data_token,
    resolve_reader_context,
    set_csrf_cookie,
    unlock_cookie_name,
    verify_data_token,
    verify_data_token_or_public_snapshot,
    view_as_refresh_refused,
)
from app.auth.rate_limit import limiter
from src.artifacts.errors import NotFound, PublicationError
from src.artifacts.secrets import (
    DEFAULT_COOKIE_TTL_SECONDS,
    handoff_key,
    mint_unlock_cookie,
    mint_viewer_cookie,
    nonce_hash,
    password_active,
    verify_secret,
)
from src.audit_helpers import log_safe

log = logging.getLogger(__name__)

#: Everything ``GET /_static/{name}`` will serve, and nothing else. An
#: allowlist rather than a sanitised join: the vendored directory holds files
#: a publication has no business fetching, and "no path escapes the root" is a
#: weaker claim than "only these seven names exist".
_STATIC_FILES: dict[str, tuple[str, str]] = {
    "mermaid.min.js": ("vendor/mermaid.min.js", "application/javascript; charset=utf-8"),
    "highlight.min.js": ("vendor/highlight.min.js", "application/javascript; charset=utf-8"),
    "highlight.min.css": ("vendor/highlight.min.css", "text/css; charset=utf-8"),
    "reader-menu.js": ("publications/reader-menu.js", "application/javascript; charset=utf-8"),
    "read-notice.js": ("publications/read-notice.js", "application/javascript; charset=utf-8"),
    "review-helper.js": ("publications/review-helper.js", "application/javascript; charset=utf-8"),
    "review.js": ("publications/review.js", "application/javascript; charset=utf-8"),
    "agnes-artifact.js": ("publications/agnes-artifact.js", "application/javascript; charset=utf-8"),
    "gate.js": ("publications/gate.js", "application/javascript; charset=utf-8"),
    "embed-gate.js": ("publications/embed-gate.js", "application/javascript; charset=utf-8"),
    "embed-diff.js": ("publications/embed-diff.js", "application/javascript; charset=utf-8"),
    "review.css": ("publications/review.css", "text/css; charset=utf-8"),
    "menu.css": ("publications/menu.css", "text/css; charset=utf-8"),
}

_STATIC_ROOT = Path(__file__).resolve().parent.parent / "web" / "static"

#: ``{a}..{b}`` — the diff spec, as one path segment so a reader can type it.
_DIFF_RE = re.compile(r"^(?P<a>\d{1,9})\.\.(?P<b>\d{1,9})$")

#: Per-publication hourly unlock ceiling (spec §8.3). The slowapi limit below
#: is per IP; this one bounds a distributed attempt on ONE publication, which
#: rotating source addresses would otherwise walk straight past.
_UNLOCK_PER_PUBLICATION_PER_HOUR = 500

#: Rate limit on the two anonymous credential-guessing surfaces.
_GUESS_LIMIT = "30/hour"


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
_DOCUMENT_ENDPOINTS = frozenset(
    {
        "head_document",
        "raw_document",
        "one_version",
        "version_embed",
        "review_frame",
        "review",
        "source",
        "export_markdown",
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
    another. :class:`src.artifacts.errors.PublicationError` already carries
    its status (see that module), so this only has to render it.
    """

    def get_route_handler(self):
        original = super().get_route_handler()
        document = getattr(self.endpoint, "__name__", "") in _DOCUMENT_ENDPOINTS
        embed = getattr(self.endpoint, "__name__", "") == "version_embed"

        async def handler(request: Request) -> Response:
            try:
                return await original(request)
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
            except PublicationError as exc:
                response = JSONResponse(exc.as_dict(), status_code=exc.status)
                apply_chrome_headers(response)
                return response

        return handler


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


def _require_host_scope(request: Request) -> None:
    """404 unless the publications-host middleware tagged this request.

    The whole reachability story of ``/_pub`` rests on this one dependency.
    """
    if not request.scope.get("agnes_publications_host"):
        raise HTTPException(status_code=404, detail={"error": "not_found"})


def _host() -> str:
    from app.instance_config import publications_config

    return (publications_config().get("host") or "").strip().lower().rstrip(".")


def _host_origin() -> str:
    host = _host()
    return f"https://{host}" if host else ""


def _service():
    from src.artifacts.service import service

    return service()


def live_data_dependency():
    """The :class:`~src.artifacts.live_data.LiveDataService` the data routes use.

    A dependency rather than a direct call so a test can inject a double
    without standing up an analytics DuckDB, a table registry and a bucket
    (``tests/test_artifacts_data_routes.py`` overrides exactly this).
    """
    from src.artifacts.live_data import live_data_service

    return live_data_service()


_LIVE = Depends(live_data_dependency)


def _data(request: Request, share_id: str) -> DataContext:
    return verify_data_token(request, share_id)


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


def _handoff_response(request: Request, challenge: HandoffRequired, *, document: bool = False) -> Response:
    """Start the one-time handoff, or tell the caller how to get in.

    Three answers, by who is asking (:func:`_challenge_format`):

    * any HTML client — a ``401`` sign-in page. In a person's browser its
      script continues into the handoff at once (what used to be a ``302``),
      or first redeems a guest invitation from the URL fragment, which the
      server never sees — a ``302`` would have sent an invited guest to a
      sign-in they cannot complete. Without script (an assistant's fetcher)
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
        ),
        status_code=401,
    )
    response.headers["www-authenticate"] = _WWW_AUTHENTICATE
    response.set_cookie(
        HANDOFF_NONCE_COOKIE,
        challenge.nonce,
        max_age=HANDOFF_NONCE_TTL_SECONDS,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
        path="/",
    )
    apply_chrome_headers(response)
    response.headers["content-security-policy"] = GATE_CSP
    return response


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
                "message": "this publication is password-protected",
                "hint": "send the password in the X-Publication-Password header",
            },
            status_code=401,
        )
        apply_chrome_headers(response)
        return response
    token = mint_csrf(request)
    response = HTMLResponse(
        pages.unlock_page(
            challenge.share_id,
            challenge.error,
            csrf_token=token,
            base_url=_host_origin(),
            instructions=_instructions(challenge.share_id, "password"),
        ),
        status_code=401,
    )
    set_csrf_cookie(response, request, token)
    apply_chrome_headers(response)
    response.headers["content-security-policy"] = GATE_CSP
    return response


def _embed_gate_response(request: Request, share_id: str, reason: str) -> Response:
    """The ``401`` a browser gets for an embed it may not read yet.

    Framable by the main origin (so the modal can learn why the frame is
    empty) and nothing else; no handoff nonce is set, because a sign-in that
    starts inside a frame lands on the main origin's handoff page, which
    refuses to be framed. The reader signs in by opening the artifact once.
    """
    parent = main_origin()
    response = HTMLResponse(pages.embed_gate_page(share_id, reason=reason, parent_origin=parent), status_code=401)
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

    The limit is editable in ``/admin/server-config``, so it is read per call
    rather than frozen at import; rebuilding on change is safe because an
    in-flight stream holds a reference to the semaphore it acquired.
    """
    from app.instance_config import publications_limits

    limit = max(1, int(publications_limits()["max_concurrent_streams"]))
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
    await semaphore.acquire()
    try:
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
                log.debug("publication stream iterator close failed", exc_info=True)
        semaphore.release()


#: How much of a document is read before deciding where the AI hints go.
#: ``<head>`` is in the first few hundred bytes of any real document; the
#: cap only bounds the buffering for one that has none.
_HEAD_SNIFF_BYTES = 16 * 1024

#: Insertion points, most specific first. ``<head`` must be followed by
#: whitespace, ``>`` or ``/`` so ``<header>`` never matches.
_INSERT_AFTER = (
    re.compile(rb"<head(?=[\s>/])[^>]*>", re.IGNORECASE),
    re.compile(rb"<html(?=[\s>/])[^>]*>", re.IGNORECASE),
    re.compile(rb"<!doctype[^>]*>", re.IGNORECASE),
)


def _insertion_point(prefix: bytes) -> int:
    for pattern in _INSERT_AFTER:
        match = pattern.search(prefix)
        if match:
            return match.end()
    return 0


def _with_head_snippet(iterator: Iterator[bytes], snippet: bytes) -> Iterator[bytes]:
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
            yield buffered[:at] + snippet + buffered[at:]
            if not exhausted:
                yield from iterator
        finally:
            close = getattr(iterator, "close", None)
            if callable(close):
                close()

    return _gen()


def _ai_snippet(ctx: ReaderContext, number: int | None) -> bytes:
    """The AI-assistant comment + relations for one served document.

    Independent of the reader-menu opt-out: the menu is a UI choice, while
    an assistant handed the link has no other way to learn what it holds.
    """
    return pages.ai_head_snippet(str(ctx.publication["share_id"]), number).encode("utf-8")


def _document_response(
    iterator: Iterator[bytes],
    *,
    request: Request,
    tail: bytes | None = None,
    frame: bool = False,
    head: bytes | None = None,
) -> StreamingResponse:
    if head:
        iterator = _with_head_snippet(iterator, head)
    body = _chain(iterator, tail) if tail else iterator
    response = StreamingResponse(_bounded(body), media_type="text/html; charset=utf-8")
    apply_content_headers(response, frame=frame, asset_origin=asset_origin_for(request))
    return response


# ---------------------------------------------------------------------------
# projections
# ---------------------------------------------------------------------------


def _meta_payload(ctx: ReaderContext) -> dict:
    pub = ctx.publication
    return {
        "share_id": pub["share_id"],
        "title": pub["title"],
        "status": pub["status"],
        "visibility": pub["visibility"],
        "head_version": pub["head_version"],
        "head_mode": pub["head_mode"],
        "reader_menu": bool(pub["reader_menu"]),
        "comments_mode": pub["comments_mode"],
        "accept_versions_mode": pub["accept_versions_mode"],
        "design_system": pub.get("design_system_ref"),
        "protected": password_active(pub),
        "updated_at": str(pub.get("updated_at") or ""),
        "your_level": ctx.level,
        "you_are_a_guest": ctx.is_guest,
    }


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
        "created_at": str(row.get("created_at") or ""),
        "author": _author_label(row, names or {}) if row.get("author_user_id") or row.get("author_guest_id") else None,
        "is_guest_proposal": bool(row.get("author_guest_id")),
        # A guest proposal's ``queries.json`` never runs — spec §4 — so this
        # is purely informational: does the review page need the "queries
        # changed" badge and its diff link?
        "queries_changed": bool(row.get("queries_hash"))
        and (base_row is None or base_row.get("queries_hash") != row.get("queries_hash")),
    }


def _author_label(row: dict, names: dict[str, str]) -> str:
    """A display name for a thread/reply author.

    Never the raw ``author_user_id``: a share link is "anybody who has it",
    and the set of user ids on an instance is not something a link holder is
    entitled to enumerate. A guest is published as their invitation's name.
    """
    if row.get("author_guest_id"):
        return str(names.get(f"guest:{row['author_guest_id']}") or "guest")
    user_id = row.get("author_user_id")
    if user_id:
        return str(names.get(f"user:{user_id}") or "a reader")
    return "unknown"


def _thread_payload(threads: list[dict], names: dict[str, str]) -> list[dict]:
    out = []
    for thread in threads:
        out.append(
            {
                "id": thread["id"],
                "version_number": thread["version_number"],
                "selector": thread.get("selector") or {},
                "body": thread.get("body") or "",
                "resolved": bool(thread.get("resolved")),
                "created_at": str(thread.get("created_at") or ""),
                "author_name": _author_label(thread, names),
                "author_guest_id": bool(thread.get("author_guest_id")),
                "replies": [
                    {
                        "id": reply["id"],
                        "body": reply.get("body") or "",
                        "created_at": str(reply.get("created_at") or ""),
                        "author_name": _author_label(reply, names),
                        "author_guest_id": bool(reply.get("author_guest_id")),
                    }
                    for reply in thread.get("replies") or []
                ],
            }
        )
    return out


def _author_names(publication_id: str, threads: list[dict]) -> dict[str, str]:
    """Resolve the user ids and guest ids one comment list mentions, in two
    queries rather than one per row."""
    user_ids = set()
    guest_ids = set()
    for thread in threads:
        for row in [thread, *(thread.get("replies") or [])]:
            if row.get("author_user_id"):
                user_ids.add(str(row["author_user_id"]))
            if row.get("author_guest_id"):
                guest_ids.add(str(row["author_guest_id"]))
    names: dict[str, str] = {}
    if user_ids:
        from src.repositories import users_repo

        repo = users_repo()
        for user_id in user_ids:
            row = repo.get_by_id(user_id)
            if row:
                names[f"user:{user_id}"] = str(row.get("name") or row.get("email") or "a reader")
    if guest_ids:
        from src.repositories import publications_repo

        for invitation in publications_repo().invitations_for(publication_id):
            if str(invitation["id"]) in guest_ids:
                names[f"guest:{invitation['id']}"] = str(invitation.get("name") or "guest")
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
published at a stable link, with versions, inline comments and guest
invitations.

A share link looks like {base}/p/<share_id>. The share id in the URL is the
only credential an anonymous reader needs for a public artifact. An artifact
whose visibility is "instance" needs an Agnes identity: open the link in a
browser (you will be redirected to sign in on the main origin and sent back)
or send `Authorization: Bearer <personal access token>`. The user creates
that token at {pat_page}; ask them for it, never for their password.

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
  /comments              JSON comment threads; POST to open one
  /feedback              JSON feedback you sent (all of it for the owner); POST to send one
  /review                the review page: select text, leave a comment
  /export/markdown       the document as Markdown
  /unlock                POST a password for a protected artifact
  /guest                 who-am-I for a guest invitation

Host-level routes: {base}/context (machine-readable manifest), {base}/ds
(design-system gallery), {base}/health.

The full know-how: {base}/skill is ONE Markdown skill (SKILL.md format)
covering publishing, sharing, versions, live data and the feedback loop —
load it into your own agent runtime. {base}/agent is a ready-made Claude Code
subagent ("artifacts-assistant") that uses it. Both are generated from the
built-in `artifact-publisher` plugin in the Agnes Library, so they match what
a Claude Code user already has installed.

You can also reach this artifact through the main Agnes origin's API
(`/api/artifacts/...`, bearer-token authenticated), the `agnes artifact ...`
CLI, or the `artifact_*` MCP tools (an agent with an MCP session already has
them) — see {base}/context for the full surface.

A password-protected artifact takes its password in the
X-Publication-Password header. A guest invitation is sent as
X-Publication-Guest: <invitation_id>.<secret>; never put either in a URL.

Comments: read GET /comments; open a thread with POST /comments and reply
with POST /comments/<thread_id>/replies (a guest may resolve or delete only
their own threads).

Feedback — the loop between assistants. The owner iterates the document
with their assistant and publishes versions; everyone else sends FEEDBACK:
one consolidated Markdown contribution about one version (not a version, not
an anchored comment). If you were handed this link to review it:

  1. read the document as Markdown: GET /export/markdown (and /meta for the
     head version number);
  2. discuss it with your human — the feedback is theirs, you draft it;
  3. send ONE consolidated feedback: POST /feedback with a JSON body
     {{"body": "<markdown>", "title": "<optional, <=200 chars>", "version": <n>}}
     (body up to 200 KB; version defaults to the head). Authenticate as a
     signed-in reader (`Authorization: Bearer <personal access token>`) or as
     an invited guest (X-Publication-Guest). Sending is open to whoever may
     comment on the artifact, and is refused once it is "final";
  4. GET /feedback shows what you sent and its status: open, addressed (in
     vN — the version that incorporated it) or dismissed.

Only the owner (or a manager) publishes versions. The owner's assistant is
notified by a `feedback` webhook, lists the open feedback
(GET /api/artifacts/<id>/feedback?status=open on the main origin), writes the
next version, then marks each one addressed in it
(PATCH /api/artifacts/<id>/feedback/<feedback_id>
{{"status": "addressed", "addressed_in_version": <n>}}). The `agnes artifact
feedback …` CLI and the `artifact_feedback_*` MCP tools do the same and accept
this link wherever they take an artifact id. The built-in
`artifact-collaboration` skill walks both sides.

Guest proposals: an invited guest may POST /versions (same body as the main
API, including `base_version` and an optional `queries` set). A proposal is
never live until a manager promotes it and its queries are validated, never
run.

Live data: an artifact may carry named catalog queries. Only a signed-in
reader's document gets a data token for them; an anonymous or guest reader
sees the stored snapshot (or, where the author allowed it, a public one).

Before contributing a version: read /meta and /versions, send the
`base_version` you worked from, always send `markdown_source` alongside HTML,
always send a one-to-two sentence `summary` and a few `keywords` (they are
what the artifacts list shows and searches), and stop if the artifact's
status is "final".
"""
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
def context() -> Response:
    """The machine-readable manifest: routes, auth and the LIVE limits.

    The limits are read at request time, not baked in, because an operator can
    change them in ``/admin/server-config`` — a manifest that advertised the
    defaults would be a document about a different instance.
    """
    from app.instance_config import publications_config, publications_limits

    limits = publications_limits()
    config = publications_config()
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
            "viewer_cookie": VIEWER_COOKIE,
            "bearer": "Authorization: Bearer <personal access token>",
            "personal_access_token_page": f"{main}{pages.PAT_PAGE_PATH}" if main else pages.PAT_PAGE_PATH,
            "guest_header": "X-Publication-Guest: <invitation_id>.<secret>",
            "password_header": "X-Publication-Password",
            "unauthenticated_response": {
                "description": (
                    "A document route a caller may not read yet (instance-only without an "
                    "identity, or password-locked) answers 401 by content negotiation. None of "
                    "the answers reveals anything about the artifact beyond its share id."
                ),
                "application/json": "JSON error (authentication_required / password_required)",
                "text/html": (
                    "a sign-in (or password) gate page with a 'For AI assistants' section; in a browser "
                    "its script continues into sign-in, or redeems a #invite= guest link first"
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
                "max_proposed_versions",
                "max_concurrent_streams",
                "max_exports_per_hour",
                "max_invitations_per_publication",
                "diff_max_bytes",
            )
        },
        "routes": _route_catalogue(),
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
                "/p/{share_id}/data/jobs/{job_id}",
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
                "Live data needs an Agnes identity: an anonymous link holder or a guest is "
                "answered 403 sign_in_required and the document shows whatever snapshot it has -- "
                "unless the author published a public snapshot (public_snapshot_allowed on a shared, "
                "public, passwordless artifact), which the two read routes serve without a token."
            ),
            "skill": "artifact-live-data",
        },
        "help": [{"href": route, "title": title} for route, title in pages.HELP_DOCUMENTS],
        "feedback": {
            "description": (
                "Artifacts are the exchange point between assistants. The owner publishes versions; "
                "a reader (or an invited guest) sends FEEDBACK -- one consolidated Markdown contribution "
                "about one version, not a version and not an anchored comment. The owner is notified by "
                "a `feedback` webhook, incorporates open feedback into a new version and marks each one "
                "addressed in that version. Only the owner or a manager publishes versions."
            ),
            "reviewer_steps": [
                "GET /p/{share_id}/export/markdown -- read the document as Markdown",
                "discuss it with your human; the feedback is theirs, you draft it",
                "POST /p/{share_id}/feedback {body, title?, version?} -- send ONE consolidated feedback",
                "GET /p/{share_id}/feedback -- what you sent, and whether it was addressed (in vN) or dismissed",
            ],
            "owner_steps": [
                "GET /api/artifacts/{id}/feedback?status=open -- the open feedback (all of it, owner/manager)",
                "POST /api/artifacts/{id}/versions -- publish the version that incorporates it",
                (
                    "PATCH /api/artifacts/{id}/feedback/{feedback_id} "
                    '{"status": "addressed", "addressed_in_version": n} -- or "dismissed" with a note'
                ),
            ],
            "endpoints": ["GET /p/{share_id}/feedback", "POST /p/{share_id}/feedback"],
            "authentication": [
                "Authorization: Bearer <personal access token> (a signed-in reader)",
                "X-Publication-Guest: <invitation_id>.<secret> (an invited guest)",
            ],
            "who_may_send": (
                "whoever may comment: the artifact's comments setting applies, a manager always may, "
                "an invited guest with an open invitation may; refused once the artifact is final or trashed"
            ),
            "visibility": "the owner and managers see every feedback; anyone else sees only their own",
            "limits": {
                "max_body_bytes": 200 * 1024,
                "max_title_chars": 200,
                "rate": "shares max_comments_per_hour",
            },
            "statuses": ["open", "addressed", "dismissed"],
            "webhook_event": "feedback",
            "link_resolution": (
                "GET /api/artifacts/by-share/{share_id} (main origin) returns the artifact id for a reader "
                "link; the CLI and MCP tools accept the link itself wherever they take an artifact id"
            ),
            "skill": "artifact-collaboration",
        },
        "guest_proposals": {
            "description": (
                "A guest invitation with may_propose=true (the default) may submit a "
                "proposed version through POST /p/{share_id}/versions with the same "
                "body as the main API's version submit, including base_version. The "
                "proposal is never live until a manager promotes it, never runs its "
                "queries (a `queries` set is validated only) and never changes data settings."
            ),
            "endpoint": "POST /p/{share_id}/versions",
            "authentication": "X-Publication-Guest: <invitation_id>.<secret>",
            "refused_when": [
                "the invitation has may_propose=false",
                "the invitation is revoked or expired",
                "the publication is finalized or trashed",
            ],
        },
        "contribute": {
            "description": (
                "The full surface an assistant needs to read or contribute to an "
                "artifact, beyond the reader routes above."
            ),
            "main_origin_api": {
                "base_url": "/api/artifacts",
                "authentication": "Authorization: Bearer <personal access token>",
                "endpoints": [
                    "GET /api/artifacts",
                    "GET /api/artifacts/{id}",
                    "GET /api/artifacts/{id}/versions",
                    "POST /api/artifacts/{id}/versions (propose a version)",
                    "PATCH /api/artifacts/{id}/versions/{n}/summary (edit a version's summary and keywords)",
                    "GET /api/artifacts/{id}/comments",
                    "POST /api/artifacts/{id}/comments",
                    "GET /api/artifacts/{id}/feedback",
                    "POST /api/artifacts/{id}/feedback (send one Markdown feedback)",
                    "GET /api/artifacts/{id}/feedback/{feedback_id}",
                    "PATCH /api/artifacts/{id}/feedback/{feedback_id} (owner: addressed / dismissed)",
                    "GET /api/artifacts/by-share/{share_id} (reader link -> artifact id)",
                    "GET /api/artifacts/design-systems",
                ],
            },
            "mcp_tools": [
                "artifact_create",
                "artifact_update",
                "artifact_propose",
                "artifact_promote",
                "artifact_get",
                "artifact_list",
                "artifact_versions",
                "artifact_diff",
                "artifact_comments",
                "artifact_comment",
                "artifact_comment_reply",
                "artifact_comment_resolve",
                "artifact_share",
                "artifact_feedback_send",
                "artifact_feedback_list",
                "artifact_feedback_get",
                "artifact_feedback_resolve",
                "artifact_set_summary",
                "artifact_suggest_summary",
            ],
            "cli": "agnes artifact ... (every command takes an artifact id, a share id or the reader link)",
            "skill": "artifact-publisher",
            "skills": ["artifact-publisher", "artifact-collaboration", "artifact-live-data"],
            "operating_rules": [
                "read /meta, /versions and /comments (or the equivalent MCP tools) before writing anything",
                "reviewing someone else's artifact? send ONE consolidated feedback, not a version",
                "always send `markdown_source` alongside HTML content",
                "always send a one-to-two sentence `summary` and a few `keywords` when publishing a version "
                "-- they are what the artifacts list shows and searches",
                "always send the `base_version` you worked from when proposing a version",
                "stop proposing once the artifact's status is 'final'",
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
        if path.startswith("/_"):
            continue  # internal plumbing: /_handoff, /_static
        out.append(
            {
                "path": path,
                "methods": sorted(route.methods or set()),
                "content": bool(getattr(route, "publication_content", False)),
            }
        )
    return sorted(out, key=lambda row: row["path"])


# ---------------------------------------------------------------------------
# static assets
# ---------------------------------------------------------------------------


@router.get("/_static/{name}", dependencies=[Depends(_require_host_scope)])
def static_asset(name: str) -> Response:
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
    response = FileResponse(path, media_type=media_type)
    apply_static_headers(response)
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
    4. the share id still resolves.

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

    nonce = request.cookies.get(HANDOFF_NONCE_COOKIE) or ""
    if not nonce or nonce_hash(nonce) != ticket.get("nonce_hash"):
        return failure
    if str(ticket.get("host") or "") != _host():
        return failure

    share_id = str(ticket.get("share_id") or "")
    user_id = str(ticket.get("user_id") or "")
    if not share_id or not user_id:
        return failure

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

    response = RedirectResponse(f"/p/{share_id}", status_code=302)
    response.set_cookie(
        VIEWER_COOKIE,
        mint_viewer_cookie(user_id, _host(), ttl_s, view_as=bool(view_as)),
        max_age=ttl_s,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
        path="/",
    )
    response.delete_cookie(HANDOFF_NONCE_COOKIE, path="/")
    apply_chrome_headers(response)
    log_safe(
        user_id=user_id,
        action="publication.viewer_session",
        resource=f"publication:{share_id}",
        params={"host": _host(), "view_as": bool(view_as)},
    )
    return response


# ---------------------------------------------------------------------------
# the documents
# ---------------------------------------------------------------------------


def _menu_tail(ctx: ReaderContext) -> bytes | None:
    """The reader-menu tag, when this publication has the menu on.

    Appended to the RESPONSE, after the last byte. Browsers execute a trailing
    script regardless of where ``</body>`` sits, and appending rather than
    splicing means the stored object is never parsed, never rewritten, and
    ``/raw`` stays byte-exact.

    With the menu off, reads are still recorded when readership is on, so the
    menu's "Reads are recorded" disclosure is appended on its own instead --
    the owner may hide the menu, not the fact that reads are tracked.
    """
    pub = ctx.publication
    if not pub.get("reader_menu"):
        if pub.get("readership_enabled"):
            return ("\n" + pages.read_notice_script_tag()).encode("utf-8")
        return None
    tag = pages.reader_menu_script_tag(
        str(pub["share_id"]),
        accept_versions_mode=str(pub.get("accept_versions_mode") or "off"),
        readership_enabled=bool(pub.get("readership_enabled")),
    )
    return ("\n" + tag).encode("utf-8")


def _record_read(ctx: ReaderContext, version_number: int, *, source: str = "page") -> None:
    """Best-effort readership recording (spec §3, off by default).

    Reader identity mirrors :attr:`ReaderContext.service_actor`: a signed-in
    user's id, a guest's id, or — for a public-link caller with neither —
    ``anonymous=True`` with no identity at all.
    """
    try:
        _service().record_read(
            publication_id=ctx.publication_id,
            version_number=version_number,
            user_id=(ctx.actor or {}).get("id") if ctx.actor is not None else None,
            guest_id=str(ctx.guest["id"]) if ctx.guest is not None else None,
            anonymous=ctx.actor is None and ctx.guest is None,
            source=source,
        )
    except Exception:
        log.exception("readership recording failed for publication=%s", ctx.publication_id)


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
    iterator = _service().read_html(ctx.publication_id, number)
    try:
        first = next(iterator)
    except StopIteration:
        first = b""
    except KeyError as exc:
        raise NotFound("the stored document is missing from the object store") from exc
    _record_read(ctx, number, source=source)
    return _Primed(first, iterator)


def _data_tail(ctx: ReaderContext, number: int | None) -> bytes | None:
    """The live-data helper tag and this reader's data token, or nothing.

    Minted here and only here, for a SIGNED-IN reader of an artifact that
    actually has live data (spec §2.3). An anonymous link holder and a guest
    get the document and no token — not a token that would be refused, no
    token at all, so nothing on the page even suggests a channel they do not
    have.
    """
    pub = ctx.publication
    if (pub.get("data_mode") or "none") == "none":
        return None
    if ctx.actor is None or not ctx.actor.get("id"):
        from app.artifacts.reader_auth import public_snapshot_allowed

        if public_snapshot_allowed(pub):
            return ("\n" + pages.live_data_script_tag(str(pub["share_id"]), "", public_snapshot=True)).encode("utf-8")
        return None
    version = _version_for_token(ctx, number)
    # ``qh`` is the HEAD's query set, not the shown version's: the data
    # routes always serve the head's queries, and the token is refused once
    # that set changes (``verify_data_token``).
    head = version if number is None else _version_for_token(ctx, None)
    token = mint_data_token(
        pub,
        user_id=str(ctx.actor["id"]),
        version_number=(version or {}).get("number"),
        queries_hash=(head or {}).get("queries_hash"),
        read_only=ctx.read_only,
    )
    return ("\n" + pages.live_data_script_tag(str(pub["share_id"]), token)).encode("utf-8")


def _version_for_token(ctx: ReaderContext, number: int | None) -> dict | None:
    """The version row the token is bound to — best effort.

    A missing row is not an error here: it mints ``qh=""``, which
    ``verify_data_token`` compares against the same missing head and so
    still accepts; the other checks (artifact, share generation, current
    access) do not depend on the row at all.
    """
    from src.repositories import publications_repo

    wanted = number if number is not None else ctx.publication.get("head_version")
    if wanted is None:
        return None
    try:
        return publications_repo().get_version(ctx.publication_id, int(wanted))
    except Exception:  # pragma: no cover - a repo that cannot answer is not a reason to refuse the page
        log.debug("artifacts: could not read version %s for the data token", wanted, exc_info=True)
        return None


def _tail(ctx: ReaderContext, number: int | None = None) -> bytes | None:
    """Everything appended to a document response, in one place."""
    parts = [part for part in (_menu_tail(ctx), _data_tail(ctx, number)) if part]
    return b"".join(parts) if parts else None


@router.get("/p/{share_id}", dependencies=[Depends(_require_host_scope)])
@_content_route
def head_document(request: Request, ctx: ReaderContext = _READ) -> Response:
    """The head version, streamed, with the reader menu appended (spec §8.5)."""
    pub = ctx.publication
    if pub.get("head_version") is None:
        raise NotFound("this publication has no live version")
    stream = _open_document(ctx, pub["head_version"], source="page")
    return _document_response(
        stream,
        request=request,
        tail=_tail(ctx, pub["head_version"]),
        head=_ai_snippet(ctx, pub["head_version"]),
    )


@router.get("/p/{share_id}/raw", dependencies=[Depends(_require_host_scope)])
@_content_route
def raw_document(request: Request, download: int = 0, ctx: ReaderContext = _READ) -> Response:
    """The stored bytes, exactly: no menu, no injection, nothing appended.

    ``?download=1`` redirects to a short-lived presigned URL rather than
    proxying the bytes — the object store is better at serving an attachment
    than this process is, and the redirect keeps a 30 MiB download off the
    stream semaphore entirely.
    """
    svc = _service()
    number = ctx.publication.get("head_version")
    if number is None:
        raise NotFound("this publication has no live version")
    if download:
        # The redirect IS the delivery here; the object store serves it. The
        # read is recorded only once the presign succeeded, so a failed one
        # is neither counted nor announced to the readership webhook.
        location = svc.presign_download(ctx.publication_id, number)
        _record_read(ctx, number, source="raw")
        response = RedirectResponse(location, status_code=302)
        apply_chrome_headers(response)
        return response
    return _document_response(_open_document(ctx, number, source="raw"), request=request)


@router.get("/p/{share_id}/v/{number}", dependencies=[Depends(_require_host_scope)])
@_content_route
def one_version(request: Request, number: int, raw: int = 0, ctx: ReaderContext = _READ) -> Response:
    """One specific version. Proposals are visible per spec §7.

    ``?raw=1`` suppresses the reader menu, matching ``/raw``'s contract for a
    non-head version.
    """
    _require_version_visibility(ctx, number)
    stream = _open_document(ctx, number, source="raw" if raw else "page")
    if raw:
        return _document_response(stream, request=request)
    return _document_response(stream, request=request, tail=_tail(ctx, number), head=_ai_snippet(ctx, number))


@router.get("/p/{share_id}/v/{number}/embed", dependencies=[Depends(_require_host_scope)])
@_content_route
def version_embed(request: Request, share_id: str, number: int, c: str = "", vs: str = "") -> Response:
    """One version as a read-only preview the MAIN Agnes origin may frame.

    The compare modal's "Side by side" tab (``/artifacts/{id}``) renders two
    of these next to each other. Same access as :func:`one_version` (the
    reader's own session, proposal visibility), but:

    * ``frame-ancestors`` names exactly the main origin and no
      ``X-Frame-Options`` is sent (:func:`app.artifacts.headers.embed_csp`);
      every other reader route stays unframable by it;
    * no reader menu and no live-data token — a preview, not a reading
      session — so ``connect-src`` is ``'none'``;
    * not recorded as a read: the person comparing is managing the
      artifact, not reading it.

    ``?c=<code>`` is the cookie-less way in: a one-time code the main origin
    minted (``POST /api/artifacts/{id}/embed-codes``), because a browser does
    not send ``pub_session`` into a frame whose top-level page is another
    site. See :func:`_embed_code_context`. Without ``c`` the reader's own
    session decides, as before.

    ``?vs=<n>`` names the version this one is shown NEXT TO. When the same
    reader may see that version too, the blocks of text that differ are
    listed in an appended JSON island and ``/_static/embed-diff.js`` marks
    them in the rendered page (:func:`_embed_diff_tail`). Anything else about
    ``vs`` -- garbage, the same number, a version the reader may not see --
    is ignored, never an error: the highlight is a hint, the preview is not.
    """
    if c:
        ctx = _embed_code_context(request, share_id, number, c)
        if ctx is None:
            return _embed_gate_response(request, share_id, "sign_in")
    else:
        ctx = resolve_reader_context(request, share_id, need="read")
    _require_version_visibility(ctx, number)
    parent = main_origin()
    stream = _service().read_html(ctx.publication_id, number)
    body = _with_head_snippet(stream, _ai_snippet(ctx, number))
    diff_tail = _embed_diff_tail(ctx, number, vs)
    if diff_tail:
        body = _chain(body, diff_tail)
    response = StreamingResponse(_bounded(body), media_type="text/html; charset=utf-8")
    apply_content_headers(response, asset_origin=asset_origin_for(request))
    apply_embed_headers(response, csp=embed_csp(asset_origin_for(request), parent), parent_origin=parent)
    return response


#: Documents above this size are previewed without a highlight: a block diff
#: of two multi-megabyte pages is not worth holding both in memory for.
_EMBED_DIFF_MAX_BYTES = 5 * 1024 * 1024


def _read_for_diff(ctx: ReaderContext, number: int) -> str | None:
    """One version's stored HTML as text, or ``None`` if too big / missing."""
    iterator = _service().read_html(ctx.publication_id, number)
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

    The other version is loaded only if THIS reader may see it (the same
    proposal rule as the embed itself), so ``vs`` cannot be used to learn
    anything about a draft the reader has no access to. ``side`` is
    ``"new"`` for the later of the two versions, ``"old"`` for the earlier.
    The JSON escapes every ``<`` so author text can never close the island.
    """
    from src.artifacts.visual_diff import changed_keys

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
    this_html = _read_for_diff(ctx, number)
    other_html = _read_for_diff(ctx, other)
    if this_html is None or other_html is None:
        return None
    payload = json.dumps({"side": "new" if number > other else "old", "keys": changed_keys(this_html, other_html)})
    payload = payload.replace("<", "\\u003c")
    return (
        '\n<script type="application/json" id="agnes-embed-diff">'
        + payload
        + '</script>\n<script src="/_static/embed-diff.js"></script>'
    ).encode("utf-8")


def _embed_code_context(request: Request, share_id: str, number: int, code: str) -> ReaderContext | None:
    """Redeem a one-time embed code into a read-only :class:`ReaderContext`.

    ``None`` on ANY failure — unknown, spent, expired, minted for another
    share, version or host, a trashed artifact, a user who no longer exists or
    no longer has read access — and the caller answers with the embed gate a
    signed-out frame gets, so a code cannot be used to probe which share ids
    exist. The code is consumed first (``kv_delete`` is get-and-delete), so a
    mismatched attempt spends it too. Nothing about the code is logged and no
    cookie is set: the preview is authorised for this one response only.

    A password-protected artifact still needs its unlock cookie (or manage
    level) — the code proves who is asking, not that they know the password.
    """
    from app.artifacts.access import at_least, human_id
    from app.artifacts.reader_auth import _password_satisfied, reader_level
    from app.coordination.factory import coordination
    from src.artifacts.secrets import embed_code_key
    from src.repositories import publications_repo, users_repo

    raw = coordination().kv_delete(embed_code_key(code))
    if not raw:
        return None
    try:
        ticket = json.loads(raw)
        bound_number = int(ticket.get("number"))
    except (AttributeError, TypeError, ValueError):
        return None
    if (
        str(ticket.get("host") or "") != _host()
        or str(ticket.get("share_id") or "") != share_id
        or bound_number != int(number)
        or not ticket.get("user_id")
    ):
        return None
    publication = publications_repo().get_by_share_id(share_id)
    if (
        publication is None
        or publication.get("status") == "trashed"
        or str(publication.get("id")) != str(ticket.get("publication_id") or "")
    ):
        return None
    user = users_repo().get_by_id(str(ticket["user_id"]))
    if user is None:
        return None
    level = reader_level(user, publication)
    if level is None:
        return None
    if password_active(publication) and not at_least(level, "manage") and not _password_satisfied(request, publication):
        return None
    return ReaderContext(
        publication=publication,
        actor={"id": human_id(user), "level": level},
        level=level,
        read_only=True,
    )


def _require_version_visibility(ctx: ReaderContext, number: int) -> dict:
    """A proposal is not readable by just any link holder (spec §7).

    Manager and above see every proposal; a contributor (signed in, or a
    guest by invitation) sees their own; an anonymous or read-level caller
    sees none. A refused proposal answers
    ``404`` rather than ``403`` — the existence of somebody's draft revision
    is itself information.
    """
    from app.artifacts.access import at_least
    from src.repositories import publications_repo

    version = publications_repo().get_version(ctx.publication_id, number)
    if version is None or version["state"] == "reserved":
        raise NotFound(f"no such version: v{number}")
    if version["state"] != "proposed":
        return version
    if at_least(ctx.level, "manage"):
        return version
    actor_id = (ctx.actor or {}).get("id")
    if actor_id and str(version.get("author_user_id") or "") == str(actor_id):
        return version
    # A guest's proposal is stored under their invitation id. ``ctx.guest``
    # is only ever set for an invitation that is still open (reader_auth
    # re-resolves it on every request), so a revoked guest loses it here too.
    guest_id = (ctx.guest or {}).get("id") if ctx.guest is not None else None
    if guest_id and str(version.get("author_guest_id") or "") == str(guest_id):
        return version
    raise NotFound(f"no such version: v{number}")


@router.get("/p/{share_id}/review/frame", dependencies=[Depends(_require_host_scope)])
@_content_route
def review_frame(request: Request, v: int | None = None, ctx: ReaderContext = _READ) -> Response:
    """The document under review, in the one embeddable content response.

    ``FRAME_CSP`` (``frame-ancestors 'self'``) instead of ``'none'``, and one
    appended ``review-helper.js`` whose ``data-origin`` names this host — so
    the selections it posts can only reach a parent on the publications host,
    not an attacker's page that managed to embed the frame.
    """
    number = v if v is not None else ctx.publication.get("head_version")
    if number is None:
        raise NotFound("this publication has no live version")
    _require_version_visibility(ctx, int(number))
    tag = (
        '\n<script src="/_static/review-helper.js" data-origin="'
        + html_mod.escape(_host_origin(), quote=True)
        + '"></script>'
    )
    stream = _open_document(ctx, int(number), source="review")
    return _document_response(
        stream, request=request, tail=tag.encode("utf-8"), frame=True, head=_ai_snippet(ctx, int(number))
    )


@router.get("/p/{share_id}/source", dependencies=[Depends(_require_host_scope)])
def source(v: int | None = None, ctx: ReaderContext = _READ) -> Response:
    """The retained source. Text, not a document: served as ``text/markdown``
    (or escaped HTML) so a browser shows it rather than rendering it — which
    is why this route is NOT a content route."""
    if v is not None:
        # ``?v=N`` must not reach a proposal the version view would hide.
        _require_version_visibility(ctx, v)
    result = _service().read_source(ctx.publication_id, v)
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

    The export counter is charged per publication per CLIENT, and the client
    key is derived here (the service cannot know who "the client" is): the
    signed-in user, the guest, or the trusted client IP.
    """
    from app.auth.client_ip import trusted_client_ip

    if v is not None:
        # Same rule as ``/source``: no side door around proposal visibility.
        _require_version_visibility(ctx, v)
    actor = ctx.actor or {}
    client_key = str(actor.get("id") or (ctx.guest or {}).get("id") or trusted_client_ip(request) or "anonymous")
    filename, content_type, body, kind = _service().export_markdown(ctx.publication_id, v, client_key=client_key)
    response = PlainTextResponse(body, media_type=content_type)
    response.headers["content-disposition"] = f'attachment; filename="{filename}"'
    response.headers["x-publication-markdown-source"] = kind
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
    from src.repositories import publication_comments_repo, publications_repo

    versions = publications_repo().list_versions(ctx.publication_id)
    payload = {
        "head_version": ctx.publication.get("head_version"),
        "updated_at": str(ctx.publication.get("updated_at") or ""),
        "versions_count": len(versions),
        "proposed_count": sum(1 for v in versions if v["state"] == "proposed"),
        "comment_threads": len(publication_comments_repo().list_threads(ctx.publication_id)),
        "status": ctx.publication["status"],
    }
    response = JSONResponse(payload)
    apply_chrome_headers(response)
    return response


@router.get("/p/{share_id}/versions", dependencies=[Depends(_require_host_scope)])
def versions(request: Request, format: str = "json", ctx: ReaderContext = _READ) -> Response:
    """The version list, as JSON or as the picker page (``?format=html``)."""
    from app.artifacts.access import at_least
    from src.repositories import publications_repo

    rows = publications_repo().list_versions(ctx.publication_id)
    head = ctx.publication.get("head_version")
    visible = []
    for row in rows:
        if row["state"] == "proposed":
            try:
                _require_version_visibility(ctx, row["number"])
            except NotFound:
                continue
        visible.append(row)
    names = _author_names(ctx.publication_id, visible)
    by_number = {r["number"]: r for r in rows}
    payload = [_version_payload(row, head, names=names, by_number=by_number) for row in visible]

    response: Response
    if format == "html":
        response = HTMLResponse(
            pages.versions_page(
                ctx.share_id,
                str(ctx.publication["title"]),
                payload,
                head,
                accept_versions=str(ctx.publication["accept_versions_mode"]) != "off",
                protected=password_active(ctx.publication),
                base_url=_host_origin(),
            )
        )
    else:
        response = JSONResponse(
            {
                "share_id": ctx.share_id,
                "head_version": head,
                "head_mode": ctx.publication["head_mode"],
                "status": ctx.publication["status"],
                "may_submit": at_least(ctx.level, "contribute")
                or str(ctx.publication["accept_versions_mode"]) == "anyone"
                or (ctx.is_guest and bool((ctx.guest or {}).get("may_propose", True))),
                "versions": payload,
            }
        )
    apply_chrome_headers(response)
    return response


@router.post("/p/{share_id}/versions", status_code=201, dependencies=[Depends(_require_host_scope)])
async def submit_version(request: Request, ctx: ReaderContext = _READ) -> Response:
    """Add a version through the reader host — a signed-in contributor's
    proposal/live version, or a guest's proposal when their invitation has
    ``may_propose`` (spec §4). Same body as the main API's
    ``POST /api/artifacts/{id}/versions``; the service decides live vs.
    proposed vs. refused, including the guest branch."""
    from pydantic import ValidationError

    from app.api.artifacts import VersionSubmit

    body = await _json_body(request)
    if body.get("base_version") is None:
        raise PublicationError("invalid_body", 400, "base_version is required")
    if body.get("queries") is not None and not isinstance(body["queries"], list):
        raise PublicationError("invalid_body", 400, "queries must be a list of query objects")
    # The reader host parses an untyped JSON object, so it validates through
    # the main API's own model: a malformed field (a non-integer
    # base_version, an over-long note) is the caller's 400, never a 500 from
    # a bare int() -- and both hosts accept exactly the same body. Only the
    # offending field names are echoed, never their (possibly content) values.
    try:
        submit = VersionSubmit.model_validate(body)
    except ValidationError as exc:
        fields = sorted({".".join(str(part) for part in err["loc"]) for err in exc.errors()})
        raise PublicationError("invalid_body", 400, "invalid field(s): " + ", ".join(fields)) from exc
    queries = submit.queries
    v = _service().submit_version(
        actor=ctx.service_actor,
        publication_id=ctx.publication_id,
        content=submit.content(),
        note=submit.note,
        base_version=submit.base_version,
        title=submit.title,
        design_system_ref=submit.design_system,
        # A guest's proposal may change the queries too; they are validated
        # and stored with the version and stay inert until a manager promotes
        # it (spec section 4) -- a proposal is never a head, and only the
        # head's manifest is ever run or served.
        queries=queries,
        # A guest's summary is theirs to write, same as a signed-in author's.
        summary=submit.summary,
        keywords=submit.keywords,
    )
    _audit_version_submit(ctx, v)
    response = JSONResponse(jsonable_encoder({**v, **_service().reader_urls(ctx.publication)}), status_code=201)
    apply_chrome_headers(response)
    return response


def _audit_version_submit(ctx: ReaderContext, version: dict) -> None:
    """One audit row per version submitted on the host — says what the
    fallback middleware cannot: which version, its resulting state, and
    whether the writer was a guest (see ``_audit_comment`` for why)."""
    log_safe(
        user_id=(ctx.actor or {}).get("id"),
        action="publication.version.submit",
        resource=f"publication:{ctx.share_id}",
        params={
            "number": version["number"],
            "state": version["state"],
            "guest": ctx.is_guest,
            "guest_id": (ctx.guest or {}).get("id") if ctx.is_guest else None,
            "surface": "reader_host",
        },
    )


@router.get("/p/{share_id}/diff/{spec}", dependencies=[Depends(_require_host_scope)])
def diff(spec: str, format: str = "unified", ctx: ReaderContext = _READ) -> Response:
    """``{a}..{b}`` in ``unified`` | ``json`` | ``html`` | ``visual``.

    ``visual`` is Agnes's own page embedding the two sandboxed frames; the
    other three come straight from the ported diff engine.
    """
    match = _DIFF_RE.match(spec)
    if not match:
        raise PublicationError("invalid_diff_spec", 400, "the diff spec must look like 3..5")
    a, b = int(match.group("a")), int(match.group("b"))
    _require_version_visibility(ctx, a)
    _require_version_visibility(ctx, b)

    response: Response
    if format == "visual":
        from src.repositories import publications_repo

        repo = publications_repo()
        older = repo.get_version(ctx.publication_id, a) or {}
        newer = repo.get_version(ctx.publication_id, b) or {}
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

    content_type, body = _service().diff(ctx.publication_id, a, b, format)
    if content_type.startswith("application/json"):
        response = Response(content=body, media_type=content_type)
    else:
        response = PlainTextResponse(body, media_type=content_type)
    apply_chrome_headers(response)
    return response


# ---------------------------------------------------------------------------
# review page
# ---------------------------------------------------------------------------


@router.get("/p/{share_id}/review", dependencies=[Depends(_require_host_scope)])
def review(request: Request, v: int | None = None, ctx: ReaderContext = _READ) -> Response:
    """The trusted review chrome (spec §8.4). Carries no author content.

    Mints the host's ``pub_csrf`` double-submit token as well: spec §8.1 puts
    reader-host CSRF on "the review page's own forms", and a reader who
    reaches a locked document from here needs the token in hand when the
    unlock panel appears — the unlock page is not the only issuer.
    """
    from app.artifacts.access import may_comment

    number = v if v is not None else ctx.publication.get("head_version")
    if number is not None:
        # Same visibility gate as the frame, the version page and the
        # exports: readership rows carry no version foreign key, so without
        # it a guessed or hidden ``v`` was counted (and webhooked) as a read.
        _require_version_visibility(ctx, int(number))
        _record_read(ctx, int(number), source="review")
    token = mint_csrf(request)
    response = HTMLResponse(
        pages.review_page(
            ctx.share_id,
            str(ctx.publication["title"]),
            version=v if v is not None else ctx.publication.get("head_version"),
            comments_open=may_comment(ctx.level, ctx.publication, is_guest=ctx.is_guest),
            signed_in=ctx.actor is not None,
            guest_hint=ctx.is_guest,
            base_url=_host_origin(),
        )
    )
    set_csrf_cookie(response, request, token)
    apply_chrome_headers(response)
    return response


# ---------------------------------------------------------------------------
# comments (same service methods as the main API)
# ---------------------------------------------------------------------------


@router.get("/p/{share_id}/comments", dependencies=[Depends(_require_host_scope)])
def list_comments(ctx: ReaderContext = _READ) -> Response:
    from app.artifacts.access import may_comment
    from src.repositories import publication_comments_repo

    threads = publication_comments_repo().list_threads(ctx.publication_id)
    names = _author_names(ctx.publication_id, threads)
    response = JSONResponse(
        {
            "share_id": ctx.share_id,
            "status": ctx.publication["status"],
            "comments_mode": ctx.publication["comments_mode"],
            "may_comment": may_comment(ctx.level, ctx.publication, is_guest=ctx.is_guest)
            and ctx.publication["status"] != "final",
            "threads": _thread_payload(threads, names),
        }
    )
    apply_chrome_headers(response)
    return response


def _require_comment_gate(ctx: ReaderContext) -> None:
    """Refuse a write the reader plainly may not make, before the service.

    The service re-checks this (``_require_comment_authority``) and is the
    authority; doing it here as well means an anonymous link holder on a
    ``comments_mode=shared`` publication gets a ``403`` from the route instead
    of a stack trip through the storage layer. Both must agree, and
    ``app.artifacts.access.may_comment`` is the one function they share.
    """
    from app.artifacts.access import may_comment
    from src.artifacts.errors import InsufficientLevel

    if not may_comment(ctx.level, ctx.publication, is_guest=ctx.is_guest):
        raise InsufficientLevel("commenting is not open to you on this publication")


@router.post("/p/{share_id}/comments", dependencies=[Depends(_require_host_scope)])
async def open_thread(request: Request, ctx: ReaderContext = _READ) -> Response:
    """Open a thread anchored to a quote in one version.

    The quote is re-verified SERVER-side against that version's text by
    ``PublicationsService.open_thread`` — the selector arrived from a page
    that embedded author-controlled script, so "the author's script says this
    quote is in its document" is not evidence (spec §8.4).
    """
    _require_comment_gate(ctx)
    body = await _json_body(request)
    version = body.get("version") or ctx.publication.get("head_version")
    if version is None:
        raise NotFound("this publication has no live version")
    thread = _service().open_thread(
        actor_or_guest=ctx.service_actor,
        publication_id=ctx.publication_id,
        version_number=int(version),
        selector={
            "exact": body.get("exact") or "",
            "prefix": body.get("prefix") or "",
            "suffix": body.get("suffix") or "",
        },
        body=body.get("body") or "",
    )
    _audit_comment(ctx, "publication.comment.create", thread["id"])
    response = JSONResponse({"id": thread["id"], "version_number": thread["version_number"]}, status_code=201)
    apply_chrome_headers(response)
    return response


@router.post("/p/{share_id}/comments/{thread_id}/replies", dependencies=[Depends(_require_host_scope)])
async def reply(thread_id: str, request: Request, ctx: ReaderContext = _READ) -> Response:
    _require_comment_gate(ctx)
    body = await _json_body(request)
    row = _service().reply(
        actor_or_guest=ctx.service_actor,
        publication_id=ctx.publication_id,
        thread_id=thread_id,
        body=body.get("body") or "",
    )
    _audit_comment(ctx, "publication.comment.reply", thread_id)
    response = JSONResponse({"id": row["id"]}, status_code=201)
    apply_chrome_headers(response)
    return response


@router.post("/p/{share_id}/comments/{thread_id}/resolve", dependencies=[Depends(_require_host_scope)])
async def resolve_thread(thread_id: str, request: Request, ctx: ReaderContext = _READ) -> Response:
    """Resolve or reopen. NOT gated by ``_require_comment_gate``: tidying up a
    thread you opened stays available when commenting is closed or the
    publication is ``final`` — the service's per-row "your own thread" rule is
    the authority here."""
    body = await _json_body(request)
    resolved = body.get("resolved")
    row = _service().resolve(
        actor_or_guest=ctx.service_actor,
        publication_id=ctx.publication_id,
        thread_id=thread_id,
        resolved=True if resolved is None else bool(resolved),
    )
    _audit_comment(ctx, "publication.comment.resolve", thread_id)
    response = JSONResponse({"id": row["id"], "resolved": bool(row.get("resolved"))})
    apply_chrome_headers(response)
    return response


@router.delete("/p/{share_id}/comments/{thread_id}", dependencies=[Depends(_require_host_scope)])
def delete_thread(thread_id: str, ctx: ReaderContext = _READ) -> Response:
    _service().delete_thread(actor_or_guest=ctx.service_actor, publication_id=ctx.publication_id, thread_id=thread_id)
    _audit_comment(ctx, "publication.comment.delete", thread_id)
    response = Response(status_code=204)
    apply_chrome_headers(response)
    return response


# ---------------------------------------------------------------------------
# feedback (wave 3): one long Markdown contribution to one version
# ---------------------------------------------------------------------------


def _feedback_payload(row: dict, ctx: ReaderContext) -> dict:
    """A feedback row as a link holder may see it: the author's frozen
    display name, never a raw user or invitation id."""
    actor = ctx.service_actor
    mine = (
        row.get("author_guest_id") == actor.get("guest_id")
        if actor.get("guest_id")
        else bool(actor.get("id")) and row.get("author_user_id") == actor.get("id")
    )
    return {
        "id": row["id"],
        "version_number": row["version_number"],
        "title": row.get("title"),
        "body_markdown": row.get("body_markdown") or "",
        "status": row["status"],
        "addressed_in_version": row.get("addressed_in_version"),
        "status_note": row.get("status_note"),
        "author_name": row.get("author_label") or "a reader",
        "mine": bool(mine),
        "created_at": str(row.get("created_at") or ""),
        "updated_at": str(row.get("updated_at") or ""),
    }


@router.get("/p/{share_id}/feedback", dependencies=[Depends(_require_host_scope)])
def list_feedback(status: str | None = None, ctx: ReaderContext = _READ) -> Response:
    """The caller's own feedback — or all of it for an owner/manager — plus
    whether sending is open to them. An anonymous link holder gets an empty
    list and ``may_submit: false``: there is no one to attribute feedback to."""
    from app.artifacts.access import may_comment

    out = _service().list_feedback(actor_or_guest=ctx.service_actor, publication_id=ctx.publication_id, status=status)
    identified = bool(ctx.actor or ctx.guest)
    response = JSONResponse(
        {
            "share_id": ctx.share_id,
            "status": ctx.publication["status"],
            "head_version": ctx.publication.get("head_version"),
            "scope": out["scope"],
            "may_submit": identified
            and may_comment(ctx.level, ctx.publication, is_guest=ctx.is_guest)
            and ctx.publication["status"] not in ("final", "trashed"),
            "counts": out.get("counts"),
            "feedback": [_feedback_payload(row, ctx) for row in out["data"]],
        }
    )
    apply_chrome_headers(response)
    return response


@router.post("/p/{share_id}/feedback", dependencies=[Depends(_require_host_scope)])
async def submit_feedback(request: Request, ctx: ReaderContext = _READ) -> Response:
    """Send ONE Markdown feedback: ``{"body", "title"?, "version"?}`` (the
    head when ``version`` is omitted). Open to whoever may comment — a
    signed-in reader (bearer token or viewer session) or a guest with an open
    invitation (``X-Publication-Guest``). Versions stay owner/manager-only."""
    _require_comment_gate(ctx)
    body = await _json_body(request)
    version = body.get("version")
    row = _service().submit_feedback(
        actor_or_guest=ctx.service_actor,
        publication_id=ctx.publication_id,
        body=body.get("body") if isinstance(body.get("body"), str) else "",
        title=body.get("title") if isinstance(body.get("title"), str) else None,
        version_number=int(version) if isinstance(version, int) and not isinstance(version, bool) else None,
    )
    log_safe(
        user_id=(ctx.actor or {}).get("id"),
        action="artifact.feedback.submit",
        resource=f"publication:{ctx.share_id}",
        params={
            "feedback": row["id"],
            "version": row["version_number"],
            "guest": ctx.is_guest,
            "surface": "reader_host",
        },
    )
    response = JSONResponse(_feedback_payload(row, ctx), status_code=201)
    apply_chrome_headers(response)
    return response


async def _json_body(request: Request) -> dict:
    try:
        payload = await request.json()
    except Exception as exc:
        raise PublicationError("invalid_body", 400, "a JSON object body is required") from exc
    if not isinstance(payload, dict):
        raise PublicationError("invalid_body", 400, "a JSON object body is required")
    return payload


def _audit_comment(ctx: ReaderContext, action: str, thread_id: str) -> None:
    """One audit row per comment mutation on the host.

    Says more than the fallback middleware could: WHICH thread, and whether
    the writer was a guest (the middleware sees no user at all for a guest and
    would attribute the row to nobody). No body, no quote, no selector —
    content never enters ``params``.
    """
    log_safe(
        user_id=(ctx.actor or {}).get("id"),
        action=action,
        resource=f"publication:{ctx.share_id}",
        params={"thread": thread_id, "guest": ctx.is_guest, "surface": "reader_host"},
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


@router.get("/p/{share_id}/data", dependencies=[Depends(_require_host_scope)])
def data_manifest(ctx: DataContext = _DATA_READ, live=_LIVE) -> Response:
    """What this document may ask for, and how fresh it currently is."""
    manifest = live.manifest_for(ctx.publication, viewer=ctx.user)
    if ctx.user is None or view_as_refresh_refused(ctx.publication, ctx.claims):
        # A public-snapshot reader reads; it never refreshes. Nor does a
        # view-as session on a shared snapshot (read-only by design).
        manifest["can_refresh"] = False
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
    if row is None or str(payload.get("publication_id") or "") != ctx.publication_id:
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


@router.get("/p/{share_id}/data/{name}", dependencies=[Depends(_require_host_scope)])
def data_snapshot(name: str, ctx: DataContext = _DATA_READ, live=_LIVE) -> Response:
    """One query's current result.

    ``viewer`` mode answers ``409 refresh_required`` rather than ``404`` when
    there is nothing cached: the result exists, it just has to be computed
    for THIS reader, and the helper knows to follow a 409 with a refresh.
    """
    snapshot = live.snapshot(ctx.publication, name, viewer=ctx.user)
    if snapshot is None:
        if (ctx.publication.get("data_mode") or "none") == "viewer":
            raise PublicationError("refresh_required", 409, "this query has not been run for you yet")
        raise PublicationError("no_snapshot", 404, "no snapshot for this query yet")
    return _data_json(snapshot)


@router.post("/p/{share_id}/data/refresh", dependencies=[Depends(_require_host_scope)])
def data_refresh(ctx: DataContext = _DATA, live=_LIVE) -> Response:
    """Ask for fresh data, in whichever way this artifact's mode allows.

    ``shared`` never runs the queries on the request thread: it enqueues ONE
    deduplicated worker job under the backing account and answers ``202``
    with the job id, because ten readers pressing Refresh are one query run
    and a reader's browser is not a place to hold a 60-second query open.
    ``viewer`` must run inline — the rows are that reader's own and nothing
    else could produce them — and answers ``200``.

    Inside the cadence, neither is an error: the answer is the last result
    plus ``next_allowed_at``, because the caller is a panel rendering itself,
    and a ``429`` would just make it show nothing.
    """
    mode = ctx.publication.get("data_mode") or "none"
    if mode == "none":
        raise PublicationError("data_disabled", 409, "this artifact does not have live data")
    if mode == "viewer":
        return _data_json(live.refresh_viewer(ctx.publication, viewer=ctx.user))
    from src.artifacts.live_data import shared_refresh_pending

    if shared_refresh_pending(live, ctx.publication) is not None:
        manifest = live.manifest_for(ctx.publication, viewer=ctx.user)
        return _data_json(
            {
                "refreshed": False,
                "generation": manifest.get("generation"),
                "next_allowed_at": manifest.get("next_allowed_at"),
                "queries": manifest.get("queries"),
            }
        )
    job_id = live.enqueue_refresh(ctx.publication_id, ctx.user_id)
    manifest = live.manifest_for(ctx.publication, viewer=ctx.user)
    log_safe(
        user_id=ctx.user_id,
        action="publication.data.refresh",
        resource=f"publication:{ctx.publication['share_id']}",
        params={"job": job_id, "mode": mode, "surface": "reader_host"},
    )
    return _data_json(
        {
            "job_id": job_id,
            "generation": manifest.get("generation"),
            "next_allowed_at": manifest.get("next_allowed_at"),
        },
        status_code=202,
    )


# ---------------------------------------------------------------------------
# unlock + guests
# ---------------------------------------------------------------------------


@router.post("/p/{share_id}/unlock", dependencies=[Depends(_require_host_scope)])
@limiter.limit(_GUESS_LIMIT)
async def unlock(request: Request, share_id: str, password: str = Form(""), csrf_token: str = Form("")) -> Response:
    """Exchange the password for a ``pub_unlock_<share_id>`` cookie (spec §8.3).

    Three defences stack here, because this is the one route that lets an
    anonymous caller guess a secret:

    * slowapi's ``30/hour`` per trusted client IP (the decorator above);
    * a per-PUBLICATION hourly counter capped at 500 in the exact-under-
      concurrency ``publication_counters`` table — rotating source addresses
      walk past the IP limit but not past this one;
    * the double-submit CSRF token, so another site cannot make a reader's
      browser unlock a publication (and thereby plant a cookie) for them.

    The cookie carries the CURRENT ``password_epoch``: a password change or a
    link rotation invalidates every cookie already issued, with no revocation
    bookkeeping.
    """
    from src.repositories import publications_repo

    # The one reader-host write that does not pass through
    # ``resolve_reader_context`` — apply its ``Origin: null`` refusal here
    # too (spec §8.1, §21.7; review N-1), so the invariant has one meaning.
    if (request.headers.get("origin") or "").strip().lower() == "null":
        raise HTTPException(status_code=403, detail={"error": "origin_not_allowed"})

    response: Response
    if not csrf_ok(request, csrf_token or request.headers.get("x-csrf-token", "")):
        response = JSONResponse({"error": "csrf_failed"}, status_code=403)
        apply_chrome_headers(response)
        return response

    publication = publications_repo().get_by_share_id(share_id)
    if publication is None or publication.get("status") == "trashed":
        raise NotFound("no such publication")

    _charge_unlock_attempt(publication["id"])

    if not password_active(publication):
        # Not locked at all (no password, or one left inert on an
        # instance artifact): nothing to unlock, and saying so is not a leak —
        # /meta already reports `protected`.
        response = RedirectResponse(f"/p/{share_id}", status_code=303)
        apply_chrome_headers(response)
        return response

    if not verify_secret(str(publication["password_hash"]), password):
        # A failed guess is deliberately NOT audited: this surface is
        # anonymous by design, so the row would be attributable to nobody,
        # and one per wrong guess is the flood spec §17 warns about. The two
        # rate limits above are what bound guessing. See the posture entry in
        # src/audit_posture.py.
        raise PasswordChallenge(share_id=share_id, error="That password was not accepted.")

    epoch = int(publication.get("password_epoch") or 0)
    response = RedirectResponse(f"/p/{share_id}", status_code=303)
    response.set_cookie(
        unlock_cookie_name(share_id),
        mint_unlock_cookie(share_id, epoch),
        max_age=DEFAULT_COOKIE_TTL_SECONDS,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
        path=f"/p/{share_id}",
    )
    apply_chrome_headers(response)
    log_safe(
        user_id=None,
        action="publication.unlock",
        resource=f"publication:{share_id}",
        params={"surface": "reader_host"},
    )
    return response


def _charge_unlock_attempt(publication_id: str) -> None:
    """The per-publication hourly unlock ceiling (spec §8.3).

    In the counters table rather than in slowapi's per-process buckets: the
    point is to bound attempts on ONE publication across every source address
    and every replica, which an in-memory bucket per process cannot do.
    """
    from datetime import UTC, datetime

    from src.artifacts.errors import QuotaExceeded
    from src.repositories import publications_repo

    repo = publications_repo()
    bucket = datetime.now(UTC).strftime("%Y-%m-%dT%H")
    with repo.engine.begin() as conn:
        used = repo.bump_counter(conn, "unlock", publication_id, bucket)
    if used > _UNLOCK_PER_PUBLICATION_PER_HOUR:
        raise QuotaExceeded(
            "too many unlock attempts on this publication in the last hour",
            hint="wait for the hour to roll over",
        )


@router.get("/p/{share_id}/guest", dependencies=[Depends(_require_host_scope)])
@limiter.limit(_GUESS_LIMIT)
def guest_identity(request: Request, ctx: ReaderContext = _READ) -> Response:
    """Who-am-I for an invitation — the review page's validation step.

    Rate-limited for the same reason ``/unlock`` is: a caller with the
    invitation ID but not the secret would otherwise have an unthrottled
    oracle. ``resolve_guest`` already answers ``None`` identically for
    unknown, revoked, expired and wrong-secret, so a refusal leaks nothing
    about which it was.
    """
    if not ctx.is_guest:
        raise PublicationError(
            "not_a_guest",
            401,
            "no valid guest invitation on this request",
            hint="send X-Publication-Guest: <invitation_id>.<secret>",
        )
    guest = ctx.guest or {}
    response = JSONResponse(
        {"id": guest.get("id"), "name": guest.get("name"), "expires_at": str(guest.get("expires_at") or "")}
    )
    apply_chrome_headers(response)
    return response


@router.post("/p/{share_id}/guest/session", dependencies=[Depends(_require_host_scope)])
@limiter.limit(_GUESS_LIMIT)
def guest_session(request: Request, ctx: ReaderContext = _READ) -> Response:
    """Exchange a guest invitation for a browser guest session on one artifact.

    Why it exists: an invitation link is ``/p/<share>/review#invite=<id>.<secret>``
    and a browser never sends the fragment, so on an instance-only artifact
    the first request is anonymous and used to be sent to a sign-in the guest
    cannot complete. The gate page's script (``/_static/gate.js``) posts the
    invitation here in the ``X-Publication-Guest`` HEADER (never a URL), and
    this mints ``pub_guest_<share_id>``: HttpOnly, host-only, ``Path=/p/<share_id>``,
    carrying the invitation id and never its secret. The reader re-checks the
    invitation is still open on every request.

    Only a header-presented invitation is exchanged — an existing cookie
    cannot mint a fresh one, so a session never outlives its 12 h ceiling
    by renewing itself. Rate-limited like ``/guest``; the resolver already
    refuses ``Origin: null`` and a cross-site page cannot attach the custom
    header without a CORS preflight this host never grants.
    """
    from app.artifacts.reader_auth import _guest_credential, guest_cookie_name
    from src.artifacts.secrets import mint_guest_cookie

    if not ctx.is_guest or _guest_credential(request) is None:
        raise PublicationError(
            "not_a_guest",
            401,
            "no valid guest invitation on this request",
            hint="send X-Publication-Guest: <invitation_id>.<secret>",
        )
    invitation_id = str((ctx.guest or {}).get("id") or "")
    response = JSONResponse({"guest": True})
    response.set_cookie(
        guest_cookie_name(ctx.share_id),
        mint_guest_cookie(invitation_id, ctx.share_id, _host()),
        max_age=DEFAULT_COOKIE_TTL_SECONDS,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="lax",
        path=f"/p/{ctx.share_id}",
    )
    apply_chrome_headers(response)
    log_safe(
        user_id=None,
        action="publication.guest_session",
        resource=f"publication:{ctx.share_id}",
        params={"guest": invitation_id, "surface": "reader_host"},
    )
    return response


# ---------------------------------------------------------------------------
# design systems (the public gallery + the machine endpoints)
# ---------------------------------------------------------------------------


def _design_bundle(ref: str, number: int | None) -> tuple[dict, dict, dict]:
    """``(meta, version_row, bundle)`` for one design-system version.

    The bundle is the blob the registration wrote; it is re-parsed here rather
    than re-validated, because a stored bundle passed validation once and its
    version is immutable.
    """
    from src.repositories import design_systems_repo

    repo = design_systems_repo()
    meta = repo.get(ref)
    if meta is None:
        raise NotFound("no such design system")
    selected = number if number is not None else meta.get("head_version")
    if selected is None:
        raise NotFound("this design system has no version")
    version = repo.get_version(meta["id"], int(selected))
    if version is None:
        raise NotFound(f"no such design-system version: v{selected}")
    raw = _service().store.get_bytes(version["bundle_key"])
    if raw is None:
        raise NotFound("the stored bundle is missing from the object store")
    return meta, version, json.loads(raw.decode("utf-8"))


def _token_sets(bundle: dict):
    from app.instance_config import publications_limits
    from src.artifacts.designs import DesignLimits
    from src.artifacts.tokens import validate_document

    limits = DesignLimits.from_config(publications_limits()["design_systems"])
    modes = bundle.get("modes") or {}
    base, dark, _warnings = validate_document(
        bundle.get("tokens") or {}, modes.get("dark"), limits=limits.token_limits()
    )
    return base, dark


def _ds_swatches(bundle: dict) -> dict:
    from src.artifacts.designkit import role_values

    base, _dark = _token_sets(bundle)
    return role_values(bundle, base)


@router.get("/ds", dependencies=[Depends(_require_host_scope)])
def design_systems(format: str = "html") -> Response:
    """The public design-system gallery (spec §12): a page, or its JSON twin.

    Public on the host, as the Hub had it: a design system is brand
    presentation, and the gallery is what makes "publish in the corporate
    design" a thing an agent can discover rather than be told.
    """
    from src.repositories import design_systems_repo

    rows = []
    for meta in design_systems_repo().list(limit=200):
        row = {
            "id": meta["id"],
            "slug": meta["slug"],
            "name": meta["name"],
            "description": meta.get("description"),
            "head_version": meta.get("head_version"),
            "updated_at": str(meta.get("updated_at") or ""),
            "forked_from": meta.get("forked_from"),
        }
        if meta.get("head_version") is not None:
            try:
                row["swatches"] = _ds_swatches(_design_bundle(meta["id"], None)[2])
            except Exception:
                # A gallery must render even when one bundle is unreadable;
                # the entry simply shows no colour strip.
                log.debug("design-system swatches unavailable for %s", meta["id"], exc_info=True)
        rows.append(row)

    if format == "json":
        response: Response = JSONResponse({"design_systems": rows})
    else:
        response = HTMLResponse(pages.design_systems_page(rows, base_url=_host_origin()))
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
        chartjs_url="",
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
        raise PublicationError("invalid_mode", 400, "mode must be all, light or dark")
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
    body = starter_html(bundle, base, dark, chartjs_url="", mermaid_url="/_static/mermaid.min.js")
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
            setattr(route, "publication_content", marked)  # noqa: B010


_mark_content_routes()


__all__ = ["router"]
