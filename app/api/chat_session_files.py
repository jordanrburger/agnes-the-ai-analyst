"""Chat session-workspace file endpoints (#1611).

A chat agent's deliverables (a rendered ``.docx``/``.pptx``, a chart, a
report) land in the session's workdir on the Agnes host — with the default
docker sandbox the session dir IS the container's ``/work`` (bind-mounted,
see ``app/chat/docker_provider.py``), and skill output written through the
``.claude`` symlink lands in the caller's per-user workspace. Until now the
web chat had no way to reach any of it (the only channel out was inline SVG
in the reply). These routes give the chat UI a list / preview / download /
save-to-Library surface over those files.

Scope and posture:

- **Owner-only.** Every route resolves the session via
  ``app.state.chat_repo`` and 404s unless it belongs to the caller — the
  same non-leaking check ``GET /api/chat/sessions/{chat_id}/messages`` uses.
- **Paths are adversarial input.** Filenames and symlinks inside the
  sandbox are chosen by whatever the agent's tool calls did, so every
  requested path is validated (no absolute paths, no ``..``, no
  backslashes) AND realpath-contained: the resolved target must live under
  the caller's session dir or their own workspace. A symlink pointing
  anywhere else (another user's workspace, ``state/system.duckdb``) fails
  containment and 404s; the listing walk applies the same rule before
  descending into a directory.
- **Downloads never render.** Responses are always
  ``Content-Disposition: attachment`` + ``nosniff``, and active content
  types (HTML/SVG/XML) are additionally pinned to
  ``application/octet-stream`` so a crafted file cannot become same-origin
  markup. Mirrors the collections raw-file posture
  (``app/api/collections.py``).
  The ONE exception is ``…/files/raw``, the preview viewer, and it is an
  exception by construction rather than by trust: it serves only the closed
  ``_PREVIEW_INLINE_MEDIA`` extension map (images + PDF), takes the media
  type FROM that map rather than from the file, and 415s everything else. An
  agent-authored ``.html`` or ``.svg`` therefore has no inline route at all —
  ``…/files/preview`` shows those as SOURCE text, never rendered.
- **Harvested first, the sandbox second (#2268).** A deliverable used to
  exist only inside the sandbox, so once the idle reaper paused a session
  every file it had produced was gone and this listing answered "No files
  here yet" for a conversation that had just built a document. The turn-end
  harvest (``app.chat.artifact_harvest``, fired from ``app.chat.manager``)
  now copies ``outputs/`` into the object store as ``agent_artifacts`` rows,
  and these routes serve those rows: a harvested file is listed, downloaded
  and previewed with no live sandbox involved at all. The sandbox is still
  consulted and still WINS for anything it holds — it has the fresher bytes
  and it also holds files outside ``outputs/``, which are never harvested —
  but it is a fallback now, not the source of truth. An engine outage
  degrades to the harvested copies instead of a 502; only a session with
  nothing harvested still surfaces the outage.
- **Provider-gated.** The host walk above is only correct for providers
  whose sandbox works directly on the host session dir (``docker``). Under
  ``chat.provider: kai-agent`` — the default — the agent runs in the
  engine's own remote sandbox and its files never land on this host, while
  the host session dir still exists and holds nothing but workspace-template
  symlinks (``prepare_session_dir`` runs for every provider). Walking it
  would list hundreds of template files that are not session output, so
  engine-backed sessions never touch the host walk: they answer with
  ``source="engine"`` and either the engine's actual sandbox files (proxied
  via ``app.chat.kai_engine_files``) or ``supported=false`` when the engine
  exposes no files channel for the chat.
"""

from __future__ import annotations

import asyncio
import logging
import mimetypes
import os
import stat
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

from app.api.artifacts_models import ArtifactOut
from app.auth.access import require_chat_access
from app.chat.artifact_harvest import sanitize_filename
from app.chat.kai_engine_files import (
    ENGINE_SANDBOX_PROVIDERS,
    EngineFilesUnavailable,
    EngineFileTooLarge,
    fetch_engine_file_bytes,
    fetch_engine_listing,
    open_engine_download,
)
from app.chat.sandbox_uploads import visible_upload_paths
from app.chat.session_files import OUTPUTS_PREFIX
from app.chat.thumbnail_gate import GateSaturated, ThumbnailGate
from app.chat.types import validate_chat_session_id
from app.chat.workdir import (
    UPLOADS_DIRNAME,
    WORKSPACE_LINK_ENTRIES,
    _safe_email_dir,
    session_dir_for,
    user_uploads_dir,
)
from app.file_response import DisconnectAwareFileResponse
from app.utils import get_data_dir
from src import deck_preview
from src.audit_helpers import log_safe
from src.images.thumbnail import AnimatedImage, ImageTooLarge, ThumbnailError, make_thumbnail
from src.object_store import object_store
from src.repositories import agent_artifacts_repo
from src.source_access import session_audience

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/chat", tags=["chat"])

#: Chat ids whose engine-listing failure has already logged a full
#: traceback this process. The Files panel polls a live session every few
#: seconds, so an outage lasting minutes used to write one full traceback
#: PER POLL for the identical stack (observed live: 8 and 3 occurrences
#: across two sessions in one evening) — the stack carries no new
#: information on the second poll onward, so only the first occurrence for
#: a given chat id gets one; later polls still warn, just without repeating
#: it. Bounded FIFO (oldest-inserted evicted first) so a long-running
#: process accumulating many distinct failing sessions cannot grow this
#: without limit.
_ENGINE_LISTING_FAILURE_LOGGED: OrderedDict[str, None] = OrderedDict()
_ENGINE_LISTING_FAILURE_LOGGED_MAX = 512


# There used to be a per-base-URL memo here, fed by "a chat that HAS a
# sandbox got a `None` listing ⇒ the engine lacks the files channel". It was
# wrong: a legacy `chat_<hex>` session (minted before the instance's
# provider switched to `kai-agent`) carries a `sandbox_id` too —
# `KaiEngineProvider._handle` mints a (dead) handle for a malformed legacy
# id, and the manager persists every spawned handle before the engine ever
# creates a chat — so "this chat has a sandbox" does not mean "this `None`
# is the ENGINE speaking about itself". It can just as easily be that one
# chat's id, or a chat the engine has never heard of, neither of which says
# anything about the engine's capability. One legacy chat 400ing at its
# root used to brand the whole engine unsupported and hand every later,
# unrelated sandboxless chat a false "upgrade your engine" warning.
#
# The engine's own 404 body for an unknown chat happens to be a distinct,
# structured shape today (`{"error": {"type": "KaiError", ...}}`), which
# looks like it could discriminate "this chat" from "this engine" without
# relying on `sandbox_id` at all. It was deliberately not used for that:
# sniffing an error body to prove a NEGATIVE is the same mistake relocated
# one layer down — a future engine version that changes that shape (with no
# reason to know this client depends on it) would misclassify a plain
# "chat not found" as "route absent" and reintroduce this exact bug class
# under a discriminator that looked sound today.
#
# The asymmetry is the actual fix: a successful listing PROVES the channel
# exists; no failure — 400, 404, malformed id, unknown chat, or a genuinely
# missing route — proves it does not, because nothing here can tell those
# apart with certainty. So capability is only ever recorded in the direction
# that can be proven, which means there is nothing left worth caching: the
# unproven state and the "prove it" default below are the same value
# (`True`), so a memo that could only ever agree with its own default would
# just be a second mechanism for one fact. See `list_session_files` for what
# an individual chat's own request still answers when IT has a sandbox and
# ITS OWN listing fails — that per-request answer is unaffected by any of
# this and never was the bug.


def _engine_listing_recovered(chat_id: str) -> None:
    """Forget ``chat_id``'s suppression after a listing succeeds.

    Without this the first outage silences the traceback for the rest of the
    process: a later, unrelated failure for the same chat would log only the
    one-line warning, and the stack that explains it would never be written.
    """
    _ENGINE_LISTING_FAILURE_LOGGED.pop(chat_id, None)


def _first_engine_listing_failure(chat_id: str) -> bool:
    """``True`` the first time this chat id's listing failure is seen this
    process, ``False`` for every later call with the same id."""
    first = chat_id not in _ENGINE_LISTING_FAILURE_LOGGED
    _ENGINE_LISTING_FAILURE_LOGGED[chat_id] = None
    _ENGINE_LISTING_FAILURE_LOGGED.move_to_end(chat_id)
    while len(_ENGINE_LISTING_FAILURE_LOGGED) > _ENGINE_LISTING_FAILURE_LOGGED_MAX:
        _ENGINE_LISTING_FAILURE_LOGGED.popitem(last=False)
    return first


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

#: Directory names never descended into during the listing walk — unambiguous
#: machine noise, at any depth.
_PRIVATE_ROOT_NAMES = frozenset({".agnes", ".agnes-runtime"})
_SKIP_DIR_NAMES = _PRIVATE_ROOT_NAMES | frozenset({".git", "node_modules", "__pycache__", ".venv", "venv"})

#: Top-level entries that are the WORKSPACE TEMPLATE, not session output.
#: ``WorkdirManager.prepare_session_dir`` symlinks these into every session
#: dir for every provider, so walking them listed the operator's bundled
#: skills, hooks and scaffolds as if the agent had just produced them — on a
#: real conversation the deliverable was buried under dozens of
#: ``scaffolds/nodejs-dashboard/...`` rows. Excluded at the TOP LEVEL only:
#: the exclusion is about "this tree came from the template", not about the
#: name, so a directory the agent itself creates deeper in the session dir is
#: unaffected.
#:
#: This also aligns the two sources: the engine's own sandbox browser filters
#: dot-directories for the same reason, so a deliverable under ``.claude/``
#: was never going to be reachable there either. The workspace prompt now
#: tells the agent to write deliverables to ``outputs/`` instead.
#:
#: This set is deliberately the SHIPPED inventory and nothing more, unlike
#: the engine walk (``app/chat/kai_engine_files.py``), which derives its set
#: from the template it packs. The two differ because what lands in the
#: session differs: ``WorkdirManager.prepare_session_dir`` links exactly these
#: entries into a host session dir, so an operator's own top-level tree (a
#: ``docs/`` the ``initial_workspace`` ships) never appears there — and when a
#: name like ``docs/`` DOES appear at the top of a host session, the turn
#: created it, and it is the deliverable this listing exists to show. The
#: engine sandbox, by contrast, receives the whole template tarball, the
#: operator's own trees included, which is why it needs the wider set.
_TEMPLATE_ENTRIES = frozenset(WORKSPACE_LINK_ENTRIES)

#: Deliverables live here by convention (the workspace prompt says so, and the
#: agent-API harvest scans the same directory). Sorted ahead of everything
#: else so the thing the user asked for is never below incidental scratch.
_OUTPUTS_PREFIX = OUTPUTS_PREFIX

#: Hard ceiling on files examined per listing — a runaway tree (a vendored
#: dependency, an extracted archive) stops here instead of stat-ing forever.
_MAX_SCAN_FILES = 20_000

#: Files returned per listing, newest-first. The UI's job is "hand me the
#: deliverables this conversation just produced", so recency is the honest
#: ranking and anything beyond this cap is noise (flagged via ``truncated``).
_MAX_LIST_FILES = 300

#: Content types that a browser could interpret as same-origin active content.
#: Downloads of these are pinned to application/octet-stream on top of the
#: attachment disposition + nosniff every response already carries.
_ACTIVE_CONTENT_TYPES = frozenset(
    {
        "text/html",
        "application/xhtml+xml",
        "image/svg+xml",
        "text/xml",
        "application/xml",
    }
)

#: Formats the browser draws itself, served inline as the real bytes by the
#: ``…/files/raw`` viewer. Deliberately a CLOSED map keyed on the extension
#: with the media type taken FROM the map — never from the file, never from
#: ``mimetypes`` — because everything else this module serves is pinned to an
#: attachment precisely so an agent-authored file cannot become same-origin
#: markup. Same closed-list posture, and the same list, as the Library's
#: ``_PREVIEW_INLINE_MEDIA`` (``app/api/collections.py``): HTML and SVG are
#: absent on purpose and must stay absent.
_PREVIEW_INLINE_MEDIA: dict[str, str] = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "webp": "image/webp",
    "pdf": "application/pdf",
}

#: Extensions whose bytes ARE the text of the preview. ``html``/``svg``/``xml``
#: belong here rather than above: shown as SOURCE in a ``<pre>``, never
#: rendered — which is the whole reason they are not in the inline map.
_PREVIEW_TEXTUAL_EXTS: frozenset[str] = frozenset(
    {
        "txt",
        "md",
        "markdown",
        "csv",
        "tsv",
        "json",
        "jsonl",
        "yaml",
        "yml",
        "log",
        "sql",
        "py",
        "html",
        "svg",
        "xml",
    }
)

#: Bytes pulled off disk (or through the engine) to build a preview. A glance
#: is capped so a 2 GB deliverable cannot be read into memory to render a
#: modal — past this the answer is "download it".
_PREVIEW_MAX_BYTES = 25 * 1024 * 1024

#: Characters returned for a textual preview.
_PREVIEW_MAX_CHARS = 20_000

_DECK_SUFFIXES = frozenset({"pptx"})
_DECK_POLL_MS = 1500
# key -> the render task, while it runs. Holding the task also keeps it
# from being garbage-collected mid-render.
_DECK_INFLIGHT: dict[str, asyncio.Task] = {}
# Renders queued or running at once. LibreOffice and PDFium are serialised
# anyway; this bounds the deck buffers held while they wait. Past it the
# answer is "rendering" and the client's next poll tries to schedule again.
_DECK_INFLIGHT_MAX = 4
# key -> (when, result) for a failure that was NOT published to the cache (the
# host, not the deck, failed), so a poll can report it instead of re-rendering
# forever. It expires, so the deck is retried once the host recovers.
_DECK_RECENT: dict[str, tuple[float, deck_preview.DeckRender]] = {}
_DECK_RECENT_MAX = 256
_DECK_RECENT_TTL_S = 60.0


@dataclass(frozen=True)
class _DeckFailure:
    """What the pane tells the reader about a failed render, and what it offers.

    ``can_retry`` only for a failure of the host rather than of the deck: those
    are never cached, so asking again can succeed. ``text_preview`` only where
    the text extractor, which does not use LibreOffice, can still read the file.
    """

    reason: str
    can_retry: bool = False
    text_preview: bool = False


_DECK_FAILURES = {
    "timeout": _DeckFailure("Rendering the slides took too long.", can_retry=True, text_preview=True),
    "worker_crash": _DeckFailure("Rendering stopped before it finished.", can_retry=True, text_preview=True),
    "memory_kill": _DeckFailure("This deck is too big to show as slides.", text_preview=True),
    "missing_dependency": _DeckFailure("Slide previews aren't set up on this Agnes instance.", text_preview=True),
    "empty_deck": _DeckFailure("This deck has no slides."),
    # LibreOffice made a PDF and only turning its pages into images failed: the
    # .pptx itself is usually fine, and the text preview reads it without
    # LibreOffice (python-pptx).
    "pdfium_error": _DeckFailure("Agnes couldn't turn these slides into images.", text_preview=True),
    "render_failed": _DeckFailure("Agnes couldn't turn these slides into images.", text_preview=True),
}
#: Everything else is LibreOffice refusing the file itself, which the text
#: extractor would most likely refuse too.
_DECK_FAILURE_DAMAGED = _DeckFailure("Agnes couldn't read this file. It may be damaged.")


def _remember_deck_result(key: str, result: deck_preview.DeckRender) -> None:
    if len(_DECK_RECENT) >= _DECK_RECENT_MAX:
        _DECK_RECENT.pop(next(iter(_DECK_RECENT)))
    _DECK_RECENT[key] = (time.monotonic(), result)


def _recent_deck_result(key: str) -> deck_preview.DeckRender | None:
    entry = _DECK_RECENT.get(key)
    if entry is None:
        return None
    if time.monotonic() - entry[0] > _DECK_RECENT_TTL_S:
        _DECK_RECENT.pop(key, None)
        return None
    return entry[1]


def _schedule_deck_render(key: str, data: bytes, name: str) -> None:
    if key in _DECK_INFLIGHT or len(_DECK_INFLIGHT) >= _DECK_INFLIGHT_MAX:
        return
    task = asyncio.get_running_loop().create_task(asyncio.to_thread(deck_preview.render_deck, data, name))
    _DECK_INFLIGHT[key] = task

    def _done(t: asyncio.Task) -> None:
        _DECK_INFLIGHT.pop(key, None)
        if t.cancelled():
            return
        exc = t.exception()
        if exc is not None:
            logger.warning("deck preview render crashed for %s", name, exc_info=exc)
            return
        if deck_preview.load_render(key) is None:
            _remember_deck_result(key, t.result())

    task.add_done_callback(_done)


def _deck_response(chat_id: str, rel: str, name: str, render: deck_preview.DeckRender) -> DeckPreviewResponse:
    if render.status == "failed":
        failure = _DECK_FAILURES.get(render.error_class or "", _DECK_FAILURE_DAMAGED)
        return DeckPreviewResponse(
            status="failed",
            path=rel,
            name=name,
            key=render.key,
            reason=failure.reason,
            can_retry=failure.can_retry,
            text_preview=failure.text_preview,
        )
    base = "/api/chat/sessions/" + quote(chat_id, safe="") + "/files/deck/slide?path=" + quote(rel, safe="")
    return DeckPreviewResponse(
        status="ready",
        path=rel,
        name=name,
        key=render.key,
        slide_total=render.slide_total,
        truncated=render.truncated,
        slides=[
            DeckSlide(
                index=s.index,
                width=s.width,
                height=s.height,
                image_url=f"{base}&key={render.key}&n={s.index}",
            )
            for s in render.slides
        ],
    )


def _deck_state(chat_id: str, rel: str, name: str, key: str) -> DeckPreviewResponse | None:
    """The answer for a known key, or None when it must be (re)computed from the file."""
    cached = deck_preview.load_render(key)
    if cached is not None:
        return _deck_response(chat_id, rel, name, cached)
    if key in _DECK_INFLIGHT:
        return DeckPreviewResponse(status="rendering", path=rel, name=name, key=key, retry_after_ms=_DECK_POLL_MS)
    recent = _recent_deck_result(key)
    if recent is not None:
        return _deck_response(chat_id, rel, name, recent)
    return None


# ---------------------------------------------------------------------------
# Provider gating
# ---------------------------------------------------------------------------

#: Providers whose sessions run in a remote engine sandbox: their files are
#: never on this host, so the routes below must not walk the host session dir
#: for them. Mirrors the provider-branching resolver pattern of
#: ``app.chat.skills_catalog.marketplace_delivery``. Defined once in
#: ``app.chat.kai_engine_files`` and shared with the turn-end harvest, so the
#: browse surface and the harvest surface can never disagree about which
#: provider keeps its files in the engine.
_ENGINE_SANDBOX_PROVIDERS = ENGINE_SANDBOX_PROVIDERS


def _files_source(chat_config: object, sandbox_id: str | None = None) -> str:
    """``"host"`` or ``"engine"`` — where this instance's session files live.

    Defensive ``getattr`` on purpose: a config double without ``provider``
    (and a MagicMock-style object) must resolve to the local, no-outbound-HTTP
    host path — the same duck-typed-double rule the provider capability flags
    follow (see tests/test_kai_engine_provider.py).
    """
    if str(getattr(chat_config, "provider", "")) == "docker":
        return "host"
    if isinstance(sandbox_id, str):
        if sandbox_id.startswith("kai-engine:"):
            return "engine"
        if sandbox_id.startswith("agnes-chatsbx-"):
            return "host"
    provider = str(getattr(chat_config, "provider", "") or "").strip().lower()
    return "engine" if provider in _ENGINE_SANDBOX_PROVIDERS else "host"


@dataclass(frozen=True)
class _SessionFilesConfig:
    base: object
    provider: str

    def __getattr__(self, name: str) -> Any:
        return getattr(self.base, name)


def config_for_session_files(chat_config: object, sandbox_id: str | None) -> object:
    source = _files_source(chat_config, sandbox_id)
    if source == _files_source(chat_config):
        return chat_config
    return _SessionFilesConfig(chat_config, "kai-agent" if source == "engine" else "docker")


def _chat_config(request: Request):
    """One definition of "the chat config", shared with the skills catalog."""
    from app.api.chat import _chat_config_for_delivery

    cfg = _chat_config_for_delivery(request)
    return config_for_session_files(cfg, getattr(request.state, "chat_files_sandbox_id", None))


#: Test seam: swaps the engine HTTP transport (httpx.ASGITransport onto the
#: stub app / MockTransport) — same injection idea as KaiEngineProvider's
#: ``transport=`` constructor arg, adapted to a module without a constructor.
_ENGINE_TRANSPORT: httpx.AsyncBaseTransport | None = None

#: Hard ceiling on one proxied engine download. The engine enforces its own
#: (smaller) cap; this bounds the proxy even against a misbehaving engine.
_MAX_PROXY_DOWNLOAD_BYTES = 100 * 1024 * 1024


def _engine_base_url(chat_config: object) -> str:
    url = str(getattr(chat_config, "kai_agent_url", "") or "").strip()
    if not url:
        # provider says kai-agent but no engine URL — operator misconfig.
        raise _engine_unavailable_502()
    return url


def _engine_unavailable_502() -> HTTPException:
    return HTTPException(status_code=502, detail={"kind": "engine_files_unavailable"})


async def _engine_token(user: dict, chat_id: str) -> str:
    """Session JWT for the engine calls — the provider's own mint, off-loop
    (it is synchronous and does a repo write; its 503 propagates as-is)."""
    from app.api.kai import mint_engine_session_token

    token, _expires = await asyncio.to_thread(mint_engine_session_token, user["email"], chat_id)
    return token


# ---------------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------------


class SessionFileEntry(BaseModel):
    path: str
    name: str
    size_bytes: int
    # Engine listings carry no mtime, so the field is optional there.
    modified_at: str | None = None
    session_id: str | None = None


class SessionFilesResponse(BaseModel):
    files: list[SessionFileEntry]
    truncated: bool
    #: Where the listing came from: "host" (docker session dir) or "engine"
    #: (the kai-agent engine's remote sandbox).
    source: str = "host"
    #: False when THIS request's engine listing came back empty-handed (a
    #: chat id the engine could not serve, or a route it does not have) —
    #: scoped to this one response, never a claim about the engine in
    #: general. True is the default for everything else, including a chat
    #: with no sandbox yet: nothing available before a sandbox exists can
    #: prove the negative, so absence of proof is reported as no warning,
    #: not as proof of the positive either. See the block comment near
    #: ``_ENGINE_LISTING_FAILURE_LOGGED`` for why no cross-chat memo backs
    #: this value.
    supported: bool = True


class SaveArtefactBody(BaseModel):
    path: str


class SaveArtefactResponse(BaseModel):
    artefact_slug: str
    library_url: str


class SlidePreview(BaseModel):
    """One slide of a ``.pptx`` preview — see ``src/office_preview.Slide``."""

    index: int
    title: str = ""
    lines: list[str] = []


class SheetPreview(BaseModel):
    """One worksheet of an ``.xlsx`` preview — see ``src/office_preview.Sheet``.

    ``rows`` is rectangular (every row padded to the widest), so the client
    renders a grid without re-deriving the column count. ``truncated`` is per
    sheet: one small tab can sit beside a 50 000-row export in the same
    workbook, and a modal-wide "showing the first rows" would be wrong about
    the small one.
    """

    name: str
    rows: list[list[str]] = []
    truncated: bool = False


class SessionFilePreview(BaseModel):
    """What to show for one session file, and how — the modal's single fetch.

    ``kind`` is the client's only switch, exactly as on the Library's sibling
    endpoint (``GET /api/collections/{id}/files/{fid}/preview``):

    * ``image`` / ``pdf`` — fetch ``raw_url``, let the browser draw it.
    * ``slides`` — ``slides`` holds the deck's text, slide by slide.
    * ``sheets`` — ``sheets`` holds the workbook's cells, sheet by sheet.
    * ``text`` — ``text`` holds it; ``truncated`` says a glance is all this is.
    * ``none`` — ``reason`` says why, in the words the modal shows.
    """

    path: str
    name: str
    kind: str
    file_type: str | None = None
    size_bytes: int | None = None
    raw_url: str | None = None
    text: str | None = None
    slides: list[SlidePreview] | None = None
    sheets: list[SheetPreview] | None = None
    truncated: bool = False
    #: ``file`` when the bytes ARE the text, ``extracted`` when this module
    #: pulled the words out of a container format (a deck, a document).
    source: str | None = None
    reason: str | None = None


class DeckSlide(BaseModel):
    index: int
    width: int
    height: int
    image_url: str


class DeckPreviewResponse(BaseModel):
    """A rendered deck, or where its render stands.

    ``rendering`` carries ``key`` and ``retry_after_ms``: poll again with
    ``key`` and the server answers from its cache without re-reading the
    file. ``failed`` and ``too_large`` carry a human ``reason``, plus whether
    asking again with ``retry`` can succeed (``can_retry``) and whether the
    text preview (``…/files/preview``) can read the file (``text_preview``).
    """

    status: Literal["rendering", "ready", "failed", "too_large"]
    path: str
    name: str
    key: str | None = None
    slides: list[DeckSlide] = []
    slide_total: int = 0
    truncated: bool = False
    reason: str | None = None
    can_retry: bool = False
    text_preview: bool = False
    retry_after_ms: int | None = None


class _PngResponse(Response):
    media_type = "image/png"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _owned_session_or_404(request: Request, chat_id: str, user: object) -> dict:
    """Return the caller as a plain user dict, 404-ing on any session the
    caller does not own (and 403-ing restricted principals, which have no
    single identity to own a session's files)."""
    user, _session = _owned_session_and_row_or_404(request, chat_id, user)
    return user


def _owned_session_and_row_or_404(request: Request, chat_id: str, user: object) -> tuple[dict, Any]:
    """Same ownership check as :func:`_owned_session_or_404`, but also hands
    back the session row a caller already paid the repo round trip for —
    e.g. ``sandbox_id``, which the engine-listing gate below reads without a
    second lookup."""
    from app.auth.session_principal import PRINCIPAL_TYPES

    if isinstance(user, PRINCIPAL_TYPES) or not isinstance(user, dict) or not user.get("email"):
        raise HTTPException(status_code=403, detail="restricted principal cannot browse session files")
    try:
        validate_chat_session_id(chat_id)
    except ValueError:
        raise HTTPException(status_code=404) from None

    repo = getattr(request.app.state, "chat_repo", None)
    if repo is None:
        raise HTTPException(status_code=503, detail={"kind": "chat_disabled"})
    s = repo.get_session(chat_id)
    if s is None or s.user_email != user["email"] or session_audience.hidden_under_view_as(s, user):
        raise HTTPException(status_code=404)
    request.state.chat_files_sandbox_id = getattr(s, "sandbox_id", None)
    return user, s


def _session_dir(email: str, chat_id: str) -> Path:
    try:
        return session_dir_for(email, chat_id)
    except ValueError:
        raise HTTPException(status_code=404) from None


def _containment_bases(email: str, chat_id: str) -> tuple[Path, ...]:
    """Real paths a served file may resolve under: the session dir itself and
    the caller's own workspace (the session dir symlinks ``.claude``,
    ``snapshots`` etc. into it — deliverables written through those links
    physically live there)."""
    ws = get_data_dir() / "users" / _safe_email_dir(email) / "workspace"
    return (_session_dir(email, chat_id), ws.resolve())


def _is_contained(resolved: Path, bases: tuple[Path, ...]) -> bool:
    return any(resolved == base or resolved.is_relative_to(base) for base in bases)


def _private_roots(bases: tuple[Path, ...]) -> tuple[Path, ...]:
    roots: list[Path] = []
    for base in bases:
        for name in _PRIVATE_ROOT_NAMES:
            try:
                roots.append((base / name).resolve())
            except (OSError, RuntimeError):
                continue
    return tuple(roots)


def _is_private_state(resolved: Path, bases: tuple[Path, ...], private_roots: tuple[Path, ...]) -> bool:
    return _is_contained(resolved, private_roots) or any(
        _PRIVATE_ROOT_NAMES.intersection(resolved.relative_to(base).parts)
        for base in bases
        if resolved.is_relative_to(base)
    )


def _validate_rel_path(raw: str) -> str:
    """Reject anything but a clean, relative, forward-slash path."""
    if _PRIVATE_ROOT_NAMES.intersection(raw.split("/")):
        raise HTTPException(status_code=404, detail="file not found")
    if not raw or raw != raw.strip():
        raise HTTPException(status_code=400, detail="path is required")
    if "\\" in raw or "\x00" in raw:
        raise HTTPException(status_code=400, detail="path contains disallowed characters")
    if raw.startswith("/") or Path(raw).is_absolute():
        raise HTTPException(status_code=400, detail="path must be relative to the session workspace")
    if any(seg in ("..", "") for seg in raw.split("/")):
        raise HTTPException(status_code=400, detail="path must not contain '..' or empty segments")
    return raw


def _resolve_file_or_404(email: str, chat_id: str, rel_path: str) -> Path:
    """Resolve ``rel_path`` against the session dir; the real target must be a
    regular file inside one of the containment bases. 404 otherwise — the
    response must not distinguish "exists but out of bounds" from "missing"."""
    sdir = _session_dir(email, chat_id)
    candidate = sdir / rel_path
    try:
        resolved = candidate.resolve(strict=True)
    except (OSError, RuntimeError):
        raise HTTPException(status_code=404, detail="file not found") from None
    bases = _containment_bases(email, chat_id)
    if not _is_contained(resolved, bases) or not resolved.is_file():
        raise HTTPException(status_code=404, detail="file not found")
    if _is_private_state(resolved, bases, _private_roots(bases)):
        raise HTTPException(status_code=404, detail="file not found")
    return resolved


def _upload_pool(email: str) -> Path | None:
    pool = user_uploads_dir(email)
    try:
        if pool.is_symlink() or not pool.is_dir():
            return None
    except OSError:
        return None
    return pool


def _pooled_upload(target: Path) -> Path | None:
    try:
        if target.is_symlink() or not target.is_file():
            return None
    except OSError:
        return None
    return target


def _chat_upload_file(email: str, chat_id: str, rel_path: str) -> Path | None:
    prefix, _, name = rel_path.partition("/")
    if prefix != UPLOADS_DIRNAME or not name or "/" in name:
        return None
    if _upload_pool(email) is None:
        return None
    target = visible_upload_paths(email, chat_id).get(name)
    return _pooled_upload(target) if target is not None else None


def _chat_upload_entries(email: str, chat_id: str) -> list[dict]:
    if _upload_pool(email) is None:
        return []
    stats: list[tuple[str, os.stat_result]] = []
    for name, path in visible_upload_paths(email, chat_id).items():
        target = _pooled_upload(path)
        if target is None:
            continue
        try:
            stats.append((name, target.stat()))
        except OSError:
            continue
    stats.sort(key=lambda item: (item[1].st_mtime, item[0]))
    return [
        {
            "path": f"{UPLOADS_DIRNAME}/{name}",
            "name": name,
            "size_bytes": st.st_size,
            "modified_at": datetime.fromtimestamp(st.st_mtime, tz=UTC).isoformat(),
        }
        for name, st in stats
    ]


def _in_output_subfolder(path: str) -> bool:
    return path.startswith(_OUTPUTS_PREFIX) and "/" in path[len(_OUTPUTS_PREFIX) :]


def _walk_session_files(email: str, chat_id: str) -> tuple[list[dict], bool]:
    """Collect files reachable from the session dir (symlinks followed while
    they stay inside the containment bases), deliverables first, capped.

    The workspace-template trees (``_TEMPLATE_ENTRIES`` — exactly what
    ``prepare_session_dir`` links into a host session, see the comment there
    for why this is NOT the engine's wider, workspace-derived set) are
    excluded at the top level — they are the operator's bundled
    skills/scaffolds, present in every session for every provider, and listing
    them buried the actual deliverable. Within what remains, ``outputs/`` sorts
    ahead of everything else and the rest is newest-first. The sandbox's
    staged ``runner.py`` is also excluded at the session root only.
    """
    sdir = _session_dir(email, chat_id)
    if not sdir.is_dir():
        return [], False

    bases = _containment_bases(email, chat_id)
    seen_dirs: set[Path] = set()
    collected: list[tuple[float, dict]] = []
    scanned = 0
    truncated = False
    private_roots = _private_roots(bases)

    for root, dirs, files in os.walk(sdir, followlinks=True):
        root_path = Path(root)
        # Prune in-place: skip noise dirs, dirs escaping containment, and
        # already-visited real dirs (symlink cycle guard).
        at_top = root_path == sdir
        kept_dirs = []
        in_outputs = root_path == sdir / _OUTPUTS_PREFIX.rstrip("/")
        for d in [] if in_outputs else sorted(dirs):
            if d in _SKIP_DIR_NAMES or (at_top and d in _TEMPLATE_ENTRIES):
                continue
            try:
                real = (root_path / d).resolve()
            except (OSError, RuntimeError):
                continue
            if not _is_contained(real, bases) or real in seen_dirs or _is_private_state(real, bases, private_roots):
                continue
            seen_dirs.add(real)
            kept_dirs.append(d)
        dirs[:] = kept_dirs

        for fname in files:
            if at_top and fname == "runner.py":
                continue
            if scanned >= _MAX_SCAN_FILES:
                truncated = True
                break
            if fname in _PRIVATE_ROOT_NAMES or (at_top and fname in _TEMPLATE_ENTRIES):
                continue
            scanned += 1
            fpath = root_path / fname
            try:
                real = fpath.resolve()
                if (
                    not _is_contained(real, bases)
                    or not real.is_file()
                    or _is_private_state(real, bases, private_roots)
                ):
                    continue
                st = real.stat()
            except (OSError, RuntimeError):
                continue
            rel = os.path.relpath(fpath, sdir)
            collected.append(
                (
                    st.st_mtime,
                    {
                        "path": rel.replace(os.sep, "/"),
                        "name": fname,
                        "size_bytes": st.st_size,
                        "modified_at": datetime.fromtimestamp(st.st_mtime, tz=UTC).isoformat(),
                    },
                )
            )
        if truncated:
            break

    # Deliverables first, then newest-first within each group.
    collected.sort(key=lambda item: (not item[1]["path"].startswith(_OUTPUTS_PREFIX), -item[0]))
    if len(collected) > _MAX_LIST_FILES:
        truncated = True
    return [entry for _, entry in collected[:_MAX_LIST_FILES]], truncated


def _attachment_headers(filename: str) -> dict[str, str]:
    # Strip CR/LF/quotes so an agent-chosen name cannot split the header or
    # break out of the quoted filename — same treatment as
    # app/chat/artifact_harvest.sanitize_filename.
    safe = os.path.basename(filename.replace("\r", "").replace("\n", "").replace('"', "")) or "download"
    # ASGI header values are encoded latin-1, so a name carrying any code
    # point above 255 (CJK, Cyrillic, emoji — all reachable, the agent picks
    # the name) would blow up building the response. Emit the same two shapes
    # Starlette's own FileResponse(filename=…) does — plain while the name
    # survives percent-quoting unchanged, RFC 5987 extended otherwise — so
    # the real name is preserved instead of mangled, and the header is always
    # pure ASCII. Mirrors app/api/attachments.py.
    quoted = quote(safe)
    disposition = f'attachment; filename="{safe}"' if quoted == safe else f"attachment; filename*=utf-8''{quoted}"
    return {
        "Content-Disposition": disposition,
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
    }


# ---------------------------------------------------------------------------
# Harvested artifacts — the copy that outlives the sandbox (#2268)
# ---------------------------------------------------------------------------


def _harvested_rows(chat_id: str) -> list[dict]:
    """Every artifact harvested for this session, newest last.

    Never raises: the Files panel degrading to "only what the sandbox still
    has" is bad, but an exception here would take the whole listing down —
    including the live half that is working fine.
    """
    try:
        return agent_artifacts_repo().list_for_session(chat_id)
    except Exception:
        logger.exception("chat_session_files: harvested-artifact lookup failed for session %s", chat_id)
        return []


def _harvested_entries(chat_id: str) -> list[dict]:
    """Harvested rows as listing entries, at the path the sandbox used.

    The harvest scans exactly ``{SANDBOX_WORKDIR}/outputs`` and stores the
    file's sanitized basename, so ``outputs/<filename>`` reconstructs the
    session-relative path the LIVE listing reports for the same file. That is
    what lets the two lists merge on ``path`` without ever showing a file
    twice — and what makes a download of a listed path resolvable from either
    side.

    A name saved more than once is listed once, as its newest copy — the one
    ``_harvested_row_for_path`` serves for that path.
    """
    by_path: dict[str, dict] = {}
    for row in _harvested_rows(chat_id):
        name = sanitize_filename(str(row.get("filename") or ""))
        created = row.get("created_at")
        path = f"{_OUTPUTS_PREFIX}{name}"
        # Rows arrive oldest first: a later row replaces an earlier one AND
        # moves to the end, so the listing stays in save order — the turn-end
        # deck pick takes the last listed deck as the newest.
        by_path.pop(path, None)
        by_path[path] = {
            "path": path,
            "name": name,
            "size_bytes": int(row.get("size_bytes") or 0),
            "modified_at": created.isoformat() if hasattr(created, "isoformat") else created,
        }
    return list(by_path.values())


def _harvested_row_for_path(chat_id: str, rel: str) -> dict | None:
    """The harvested row a session-relative path refers to, if any.

    Only ``outputs/<name>`` can match — a harvested artifact is always a flat
    file directly under ``outputs/`` — so a nested or elsewhere path is
    answered without touching the repo.
    """
    if not rel.startswith(_OUTPUTS_PREFIX):
        return None
    name = rel[len(_OUTPUTS_PREFIX) :]
    if not name or "/" in name:
        return None
    # Newest first: a deliverable re-saved under the same name must win over
    # the copy it replaced (rows arrive ordered created_at, id ascending).
    for row in reversed(_harvested_rows(chat_id)):
        if sanitize_filename(str(row.get("filename") or "")) == name:
            return row
    return None


async def _harvested_bytes(row: dict) -> bytes | None:
    """The artifact's bytes from the object store, or ``None`` when the store
    is unconfigured / the object is gone (a row without its blob is a
    "missing file", never a 500)."""
    store = object_store()
    if store is None:
        return None
    try:
        return await asyncio.to_thread(store.get_bytes, row["object_key"])
    except Exception:
        logger.exception("chat_session_files: object-store read failed for %s", row.get("object_key"))
        return None


async def _harvested_download(chat_id: str, rel: str) -> Response | None:
    """A download response served from the harvested copy, or ``None`` when
    there is none. Identical posture to the live paths: attachment, nosniff,
    active content types pinned to a non-renderable one."""
    row = _harvested_row_for_path(chat_id, rel)
    if row is None:
        return None
    data = await _harvested_bytes(row)
    if data is None:
        return None
    name = sanitize_filename(str(row.get("filename") or ""))
    return Response(
        content=data,
        media_type=_download_media_type(name),
        headers=_attachment_headers(name),
    )


async def _harvested_preview_bytes(chat_id: str, rel: str, max_bytes: int = _PREVIEW_MAX_BYTES) -> bytes | None:
    """Preview bytes from the harvested copy, honouring the same size
    ceiling as the live paths."""
    row = _harvested_row_for_path(chat_id, rel)
    if row is None:
        return None
    if int(row.get("size_bytes") or 0) > max_bytes:
        raise _TooLargeToPreview
    data = await _harvested_bytes(row)
    if data is not None and len(data) > max_bytes:
        raise _TooLargeToPreview
    return data


def _merge_harvested(live: SessionFilesResponse, harvested: list[dict]) -> SessionFilesResponse:
    """Live listing + the harvested files it does not already contain.

    The live sandbox wins on collision: it has the fresher bytes for a file
    that was rewritten after its harvest, and its entry carries the mtime the
    harvested one cannot. Deliverables stay first (a stable sort, so each
    group keeps the order its source produced) and the whole thing stays
    capped at ``_MAX_LIST_FILES``. When the harvested files do not all fit,
    the cap drops the OLDEST ones: they arrive in save order, and the newest
    saves are the ones a reader (and the turn-end deck pick) is looking for.
    """
    if not harvested:
        return live
    known = {f.path for f in live.files}
    extra = [SessionFileEntry(**h) for h in harvested if h["path"] not in known]
    # Harvested files sort right after the live deliverables, so that is the
    # room the cap leaves them.
    room = max(0, _MAX_LIST_FILES - sum(f.path.startswith(_OUTPUTS_PREFIX) for f in live.files))
    dropped = len(extra) > room
    extra = extra[len(extra) - room :] if dropped else extra
    extra = [f for f in extra if f.path.startswith(_OUTPUTS_PREFIX)] + [
        f for f in reversed(extra) if not f.path.startswith(_OUTPUTS_PREFIX)
    ]
    merged = list(live.files) + extra
    merged.sort(key=lambda f: not f.path.startswith(_OUTPUTS_PREFIX))
    truncated = live.truncated or dropped or len(merged) > _MAX_LIST_FILES
    return SessionFilesResponse(
        files=merged[:_MAX_LIST_FILES],
        truncated=truncated,
        source=live.source,
        # Something IS here, whatever the sandbox's fate — the whole point.
        supported=True,
    )


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


@router.get("/sessions/{chat_id}/files", response_model=SessionFilesResponse)
async def list_session_files(
    chat_id: str,
    request: Request,
    user: dict = Depends(require_chat_access),
) -> SessionFilesResponse:
    """List files in this chat session's workspace, newest-first.

    Answers from two sources, harvested first (#2268): every file this
    session's turns wrote to ``outputs/`` was copied out of the sandbox as it
    was produced, so it is listed whether or not the sandbox still exists.
    The live sandbox is merged on top — it wins for a file it still holds
    (fresher bytes, real mtime) and contributes everything outside
    ``outputs/``, which is never harvested.

    The live half walks the session dir (including the
    ``.claude``/``snapshots``/… links into your workspace, where skills write
    their deliverables), skipping machine noise (``.git``, ``__pycache__``,
    …) and anything resolving outside your own session/workspace. Returns at
    most 300 entries, deliverables first; ``truncated`` reports when more
    existed. Sessions on an engine-sandbox provider (``kai-agent``) never
    walk the host dir — see the module docstring; they report
    ``source="engine"``.

    An engine-sandbox session with no ``sandbox_id`` yet (a brand-new chat,
    or one whose sandbox was torn down) never asks the engine at all: this
    route is polled the instant a conversation opens, well before the first
    turn can mint a sandbox, and the engine has no way to know a chat id it
    has never seen — every such poll used to land a "chat not found" 404 on
    the engine's own log for no reason. The answer is the same shape a 404
    from the engine gives today, just without the round trip.

    ``supported`` in that no-sandbox answer is always ``True`` — not a claim
    that this engine is known to expose the files channel, but the honest
    absence of a claim that it does not. Nothing available before a sandbox
    exists can establish the negative (see the block comment above
    ``_ENGINE_LISTING_FAILURE_LOGGED``), so the drawer shows "no files here
    yet" rather than an unearned "upgrade your engine" warning. A genuinely
    outdated engine still surfaces that warning honestly once THIS chat has
    its own sandbox and its own listing fails — see ``_list_engine_files``.
    """
    user, session = await asyncio.to_thread(_owned_session_and_row_or_404, request, chat_id, user)
    cfg = _chat_config(request)
    return await list_files_for_chat(user, chat_id, cfg, sandbox_id=getattr(session, "sandbox_id", None))


async def list_files_for_chat(
    user: dict, chat_id: str, cfg: object, *, sandbox_id: str | None, live: bool = True
) -> SessionFilesResponse:
    """Engine/host branch shared by the web chat file browser
    (:func:`list_session_files`) and the agent-job files route
    (``app.api.agent_runtime.list_agent_job_files``) — the two call sites
    must never independently decide where a session's files live, which is
    exactly the discrepancy Devin Review flagged on #3082: the job route
    originally always walked the host dir, so a job running on the
    ``kai-agent`` engine listed nothing while its run was still in flight.

    ``sandbox_id`` is the caller's own lookup (a session row's field for the
    web route, the job's session row for the job route) — this function does
    no ownership check of its own.
    """
    harvested = await asyncio.to_thread(_harvested_entries, chat_id)
    uploads = await asyncio.to_thread(_chat_upload_entries, user["email"], chat_id)
    stored = uploads + harvested
    if _files_source(cfg, sandbox_id) == "engine":
        if not live:
            return _merge_harvested(
                SessionFilesResponse(files=[], truncated=False, source="engine", supported=True),
                stored,
            )
        if not sandbox_id:
            # Still validate the engine URL: a provider misconfiguration
            # (kai-agent with no kai_agent_url) is a fixed fact about this
            # instance, not a capability guess, and must surface even before
            # any chat has a sandbox.
            _engine_base_url(cfg)
            return _merge_harvested(
                SessionFilesResponse(files=[], truncated=False, source="engine", supported=True),
                stored,
            )
        try:
            live = await _list_engine_files(user, chat_id, cfg)
            _engine_listing_recovered(chat_id)
        except HTTPException as exc:
            if exc.status_code != 503:
                raise
            return _merge_harvested(
                SessionFilesResponse(files=[], truncated=False, source="engine", supported=True),
                stored,
            )
        except EngineFilesUnavailable:
            # The traceback is identical every poll of the same outage, so
            # only the first one for this chat id is worth its weight in
            # the log — see _first_engine_listing_failure.
            loud = _first_engine_listing_failure(chat_id)
            repeat_note = "" if loud else " (repeat poll, traceback suppressed — see the first occurrence)"
            if not harvested:
                logger.warning(
                    "chat_session_files: engine listing unavailable for session %s%s",
                    chat_id,
                    repeat_note,
                    exc_info=loud,
                )
                raise _engine_unavailable_502() from None
            logger.warning(
                "chat_session_files: engine listing unavailable for session %s — serving %d stored file(s)%s",
                chat_id,
                len(stored),
                repeat_note,
                exc_info=loud,
            )
            live = SessionFilesResponse(files=[], truncated=False, source="engine", supported=False)
        return _merge_harvested(live, stored)
    files, truncated = await asyncio.to_thread(_walk_session_files, user["email"], chat_id)
    host = SessionFilesResponse(files=[SessionFileEntry(**f) for f in files], truncated=truncated)
    return _merge_harvested(host, stored)


async def _list_engine_files(user: dict, chat_id: str, cfg: object) -> SessionFilesResponse:
    """Proxy the listing from the engine's sandbox file browser.

    Raises :class:`EngineFilesUnavailable` rather than mapping it to a 502
    here: whether an unreachable engine is fatal depends on what has been
    harvested for this session, which only the caller knows.
    """
    token = await _engine_token(user, chat_id)
    listing = await fetch_engine_listing(
        base_url=_engine_base_url(cfg),
        chat_id=chat_id,
        token=token,
        max_files=_MAX_LIST_FILES,
        transport=_ENGINE_TRANSPORT,
    )
    if listing is None:
        # This chat's own listing came back empty-handed — a malformed or
        # unknown chat id, or a genuinely absent route, and this call cannot
        # tell those apart (see the comment above `_ENGINE_LISTING_FAILURE_
        # LOGGED`). `supported=False` here is scoped to THIS response only:
        # it is never written anywhere the no-sandbox branch (or any other
        # chat) could read it back as evidence about the engine itself.
        return SessionFilesResponse(files=[], truncated=False, source="engine", supported=False)
    entries, truncated = listing
    files: list[SessionFileEntry] = []
    for entry in entries:
        # Engine listings reflect agent-chosen names — re-validate each path
        # with the same rule the download route enforces, drop what fails.
        try:
            _validate_rel_path(entry["path"])
        except HTTPException:
            continue
        if _in_output_subfolder(entry["path"]):
            continue
        files.append(SessionFileEntry(**entry))
    # Engine listings carry no mtime to sort by, but the deliverables-first
    # promise holds: outputs/ ahead of everything, then stable by path.
    files.sort(key=lambda f: (not f.path.startswith(_OUTPUTS_PREFIX), f.path))
    return SessionFilesResponse(files=files, truncated=truncated, source="engine", supported=True)


@router.get("/sessions/{chat_id}/files/download")
async def download_session_file(
    chat_id: str,
    request: Request,
    path: str = Query(..., description="Session-relative file path, as returned by the listing."),
    user: dict = Depends(require_chat_access),
) -> Response:
    """Download one file from this chat session's workspace.

    Served from the live sandbox when it still has the file, and from the
    harvested copy otherwise (#2268) — a deliverable stays downloadable long
    after the sandbox that produced it is gone. Always an attachment with
    ``nosniff`` either way; HTML/SVG/XML bodies are additionally pinned to
    ``application/octet-stream`` so a generated file can never render as
    same-origin active content. 404 for a missing path and for anything
    resolving outside your session dir / workspace alike.
    """
    user = _owned_session_or_404(request, chat_id, user)
    rel = _validate_rel_path(path)
    upload = await asyncio.to_thread(_chat_upload_file, user["email"], chat_id, rel)
    if upload is not None:
        return DisconnectAwareFileResponse(
            path=str(upload),
            media_type=_download_media_type(upload.name),
            headers=_attachment_headers(upload.name),
        )
    cfg = _chat_config(request)
    return await download_file_for_chat(user, chat_id, rel, cfg)


async def download_file_for_chat(
    user: dict, chat_id: str, rel: str, cfg: object, within_outputs: bool = False
) -> Response:
    """Engine/host branch shared by the web chat file browser
    (:func:`download_session_file`) and the agent-job download route
    (``app.api.agent_runtime.download_agent_job_file``) — see
    :func:`list_files_for_chat`'s docstring for why the two must share one
    definition of where a session's files live.
    """
    if _files_source(cfg) == "engine":
        return await _download_engine_file(user, chat_id, rel, cfg)
    try:
        resolved = _resolve_file_or_404(user["email"], chat_id, rel)
    except HTTPException:
        harvested = await _harvested_download(chat_id, rel)
        if harvested is None:
            raise
        return harvested

    if within_outputs:
        if not _in_outputs_tree(user["email"], chat_id, resolved):
            raise HTTPException(status_code=404, detail="file not found")
        opened = _open_outputs_file(user["email"], chat_id, resolved)
        if opened is None:
            raise HTTPException(status_code=404, detail="file not found")
        return _fd_file_response(opened[0], opened[1], resolved.name)
    return DisconnectAwareFileResponse(
        path=str(resolved),
        media_type=_download_media_type(resolved.name),
        headers=_attachment_headers(resolved.name),
    )


def _in_outputs_tree(email: str, chat_id: str, resolved: Path) -> bool:
    session_dir = _session_dir(email, chat_id)
    if (session_dir / "outputs").is_symlink():
        return False
    return _is_contained(resolved, (session_dir.resolve() / "outputs",))


def _fd_real_path(fd: int, fallback: Path) -> Path | None:
    proc_path = f"/proc/self/fd/{fd}"
    if not os.path.islink(proc_path):
        logger.warning("chat_session_files: /proc/self/fd unavailable, refusing descriptor re-check for %s", fallback)
        return None
    try:
        return Path(os.readlink(proc_path))
    except OSError:
        return None


def _open_outputs_file(email: str, chat_id: str, resolved: Path) -> tuple[int, int] | None:
    outputs_root = _session_dir(email, chat_id).resolve() / "outputs"
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(resolved, flags)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        actual = _fd_real_path(fd, resolved)
        if stat.S_ISREG(info.st_mode) and actual is not None and _is_contained(actual, (outputs_root,)):
            return fd, info.st_size
    except OSError:
        pass
    os.close(fd)
    return None


def _fd_file_response(fd: int, size: int, filename: str) -> StreamingResponse:
    async def body():
        remaining = size
        try:
            while remaining > 0:
                chunk = await asyncio.to_thread(os.read, fd, min(65536, remaining))
                if not chunk:
                    return
                remaining -= len(chunk)
                yield chunk
        finally:
            os.close(fd)

    return StreamingResponse(
        body(),
        media_type=_download_media_type(filename),
        headers={**_attachment_headers(filename), "Content-Length": str(size)},
    )


async def file_exists_for_chat(user: dict, chat_id: str, rel: str, cfg: object, within_outputs: bool = False) -> bool:
    if _files_source(cfg) == "engine":
        token = await _engine_token(user, chat_id)
        try:
            opened = await open_engine_download(
                base_url=_engine_base_url(cfg),
                chat_id=chat_id,
                path=rel,
                token=token,
                max_bytes=_MAX_PROXY_DOWNLOAD_BYTES,
                transport=_ENGINE_TRANSPORT,
            )
        except EngineFileTooLarge:
            return False
        except EngineFilesUnavailable:
            return _harvested_row_for_path(chat_id, rel) is not None
        if opened is None:
            return _harvested_row_for_path(chat_id, rel) is not None
        _iterator, handle = opened
        await handle.aclose()
        return True
    try:
        resolved = _resolve_file_or_404(user["email"], chat_id, rel)
    except HTTPException:
        return _harvested_row_for_path(chat_id, rel) is not None
    if within_outputs:
        return _in_outputs_tree(user["email"], chat_id, resolved)
    return True


def _download_media_type(filename: str) -> str:
    """Filename-derived media type with active content pinned to a
    non-renderable one — never taken from any upstream header."""
    media_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    if media_type in _ACTIVE_CONTENT_TYPES:
        media_type = "application/octet-stream"
    return media_type


async def _download_engine_file(user: dict, chat_id: str, rel: str, cfg: object) -> Response:
    """Stream one engine sandbox file through, with the exact response
    posture of the host path (attachment + nosniff + pinned media type).

    Falls back to the harvested copy when the engine no longer has the file
    (404 — the sandbox is gone) or cannot be reached at all: those are the
    two ways a produced deliverable used to become unreachable.
    """
    token = await _engine_token(user, chat_id)
    try:
        opened = await open_engine_download(
            base_url=_engine_base_url(cfg),
            chat_id=chat_id,
            path=rel,
            token=token,
            max_bytes=_MAX_PROXY_DOWNLOAD_BYTES,
            transport=_ENGINE_TRANSPORT,
        )
    except EngineFileTooLarge:
        raise HTTPException(status_code=413, detail="File exceeds the download size ceiling.") from None
    except EngineFilesUnavailable:
        harvested = await _harvested_download(chat_id, rel)
        if harvested is not None:
            logger.warning(
                "chat_session_files: engine download unavailable for session %s — serving the harvested copy",
                chat_id,
                exc_info=True,
            )
            return harvested
        logger.warning("chat_session_files: engine download unavailable for session %s", chat_id, exc_info=True)
        raise _engine_unavailable_502() from None
    if opened is None:
        harvested = await _harvested_download(chat_id, rel)
        if harvested is not None:
            return harvested
        raise HTTPException(status_code=404, detail="file not found")
    iterator, handle = opened
    name = rel.rsplit("/", 1)[-1]
    return StreamingResponse(
        iterator,
        media_type=_download_media_type(name),
        headers=_attachment_headers(name),
        background=BackgroundTask(handle.aclose),
    )


# ---------------------------------------------------------------------------
# Preview — "did it build the deck I asked for?" without a download
# ---------------------------------------------------------------------------


def _preview_ext(name: str) -> str:
    dot = name.rfind(".")
    return name[dot + 1 :].lower() if dot > 0 else ""


class _TooLargeToPreview(Exception):
    """Bytes exist but exceed ``_PREVIEW_MAX_BYTES`` — a `none` preview, not
    an error: the row still downloads, and saying so is the useful answer."""


async def _preview_bytes(user: dict, chat_id: str, rel: str, cfg: object, max_bytes: int | None = None) -> bytes | None:
    """The file's bytes for preview purposes, from whichever sandbox holds
    them — or from the harvested copy when neither does (#2268). ``None``
    when the path does not resolve to a readable file anywhere: the same
    non-leaking 404 shape the download route uses."""
    if max_bytes is None:
        max_bytes = _PREVIEW_MAX_BYTES
    upload = await asyncio.to_thread(_chat_upload_file, user["email"], chat_id, rel)
    if upload is not None:
        if upload.stat().st_size > max_bytes:
            raise _TooLargeToPreview
        return await asyncio.to_thread(upload.read_bytes)
    if _files_source(cfg) == "engine":
        token = await _engine_token(user, chat_id)
        try:
            data = await fetch_engine_file_bytes(
                base_url=_engine_base_url(cfg),
                chat_id=chat_id,
                path=rel,
                token=token,
                max_bytes=max_bytes,
                transport=_ENGINE_TRANSPORT,
            )
        except EngineFileTooLarge:
            raise _TooLargeToPreview from None
        except EngineFilesUnavailable:
            harvested = await _harvested_preview_bytes(chat_id, rel, max_bytes)
            if harvested is not None:
                return harvested
            logger.warning("chat_session_files: engine preview unavailable for session %s", chat_id, exc_info=True)
            raise _engine_unavailable_502() from None
        if data is not None:
            return data
        return await _harvested_preview_bytes(chat_id, rel, max_bytes)
    try:
        resolved = _resolve_file_or_404(user["email"], chat_id, rel)
    except HTTPException:
        harvested = await _harvested_preview_bytes(chat_id, rel, max_bytes)
        if harvested is None:
            raise
        return harvested
    if resolved.stat().st_size > max_bytes:
        raise _TooLargeToPreview
    return await asyncio.to_thread(resolved.read_bytes)


class SessionFileTooLarge(Exception):
    pass


async def read_session_file_bytes(request: Request, session: Any, rel_path: str, max_bytes: int) -> bytes | None:
    from app.api.chat import _chat_config_for_delivery

    rel = _validate_rel_path(rel_path)
    cfg = config_for_session_files(_chat_config_for_delivery(request), getattr(session, "sandbox_id", None))
    try:
        return await _preview_bytes({"email": session.user_email}, session.id, rel, cfg, max_bytes=max_bytes)
    except _TooLargeToPreview:
        raise SessionFileTooLarge from None
    except HTTPException as exc:
        if exc.status_code == 404:
            return None
        raise


@router.get("/sessions/{chat_id}/files/preview", response_model=SessionFilePreview)
async def preview_session_file(
    chat_id: str,
    request: Request,
    path: str = Query(..., description="Session-relative file path, as returned by the listing."),
    user: dict = Depends(require_chat_access),
) -> SessionFilePreview:
    """What to show for one session file, and how.

    The point of this endpoint is the deliverable a browser cannot draw. A
    ``.pptx`` handed to an ``<iframe>`` is a download prompt, so a deck (and a
    ``.docx``, and an ``.xlsx``) is previewed as its own content, read
    straight out of the OOXML archive by ``src/office_preview`` — no optional
    extra, no conversion service. Images and PDFs point at the sibling ``…/raw`` viewer; textual
    files carry their own first ``_PREVIEW_MAX_CHARS``; everything else
    reports ``kind="none"`` with the sentence the modal shows.

    Deliberately one endpoint for every format, mirroring the Library's
    ``…/files/{id}/preview``: the client must not have to know which
    extensions are safe to stream inline — that list is a security boundary
    and it lives on this side.
    """
    user = _owned_session_or_404(request, chat_id, user)
    rel = _validate_rel_path(path)
    cfg = _chat_config(request)
    name = rel.rsplit("/", 1)[-1]
    ext = _preview_ext(name)

    def out(**fields: Any) -> SessionFilePreview:
        """Every return below is the same envelope with a different payload —
        keep the identity fields in one place so a branch cannot forget one."""
        return SessionFilePreview(path=rel, name=name, file_type=ext or None, **fields)

    if ext in _PREVIEW_INLINE_MEDIA:
        # Never read these here: the browser fetches the bytes itself from
        # …/raw, which is the one route allowed to serve them inline.
        return out(
            kind="image" if ext != "pdf" else "pdf",
            raw_url=("/api/chat/sessions/" + quote(chat_id, safe="") + "/files/raw?path=" + quote(rel, safe="")),
        )

    from src.office_preview import is_office_preview_ext

    office_kind = is_office_preview_ext(ext)
    if office_kind is None and ext not in _PREVIEW_TEXTUAL_EXTS:
        return out(
            kind="none",
            reason=f"No preview for '.{ext or 'unknown'}' files — download it to open it.",
        )

    try:
        data = await _preview_bytes(user, chat_id, rel, cfg)
    except _TooLargeToPreview:
        return out(
            kind="none",
            reason=(f"This file is larger than {_PREVIEW_MAX_BYTES // 1024 // 1024} MB — download it to open it."),
        )
    if data is None:
        raise HTTPException(status_code=404, detail="file not found")

    if office_kind == "slides":
        from src.office_preview import pptx_slides

        slides, truncated = await asyncio.to_thread(pptx_slides, data)
        if not slides:
            return out(
                kind="none",
                size_bytes=len(data),
                reason="This presentation's slides could not be read — download it to open it.",
            )
        return out(
            kind="slides",
            size_bytes=len(data),
            slides=[SlidePreview(index=s.index, title=s.title, lines=s.lines) for s in slides],
            truncated=truncated,
            source="extracted",
        )

    if office_kind == "sheets":
        from src.office_preview import xlsx_sheets

        sheets, truncated = await asyncio.to_thread(xlsx_sheets, data)
        if not sheets:
            return out(
                kind="none",
                size_bytes=len(data),
                reason="This workbook's sheets could not be read — download it to open it.",
            )
        return out(
            kind="sheets",
            size_bytes=len(data),
            sheets=[SheetPreview(name=s.name, rows=s.rows, truncated=s.truncated) for s in sheets],
            truncated=truncated,
            source="extracted",
        )

    if office_kind == "text":
        from src.office_preview import docx_paragraphs

        text, truncated = await asyncio.to_thread(docx_paragraphs, data)
        if not text:
            return out(
                kind="none",
                size_bytes=len(data),
                reason="This document's text could not be read — download it to open it.",
            )
        return out(
            kind="text",
            size_bytes=len(data),
            text=text[:_PREVIEW_MAX_CHARS],
            truncated=truncated or len(text) > _PREVIEW_MAX_CHARS,
            source="extracted",
        )

    text = data.decode("utf-8", errors="replace")
    return out(
        kind="text",
        size_bytes=len(data),
        text=text[:_PREVIEW_MAX_CHARS],
        truncated=len(text) > _PREVIEW_MAX_CHARS,
        source="file",
    )


def _inline_headers(filename: str) -> dict[str, str]:
    """Viewer response posture: inline, non-sniffable, framable only by us.

    The app-wide defaults are ``X-Frame-Options: DENY`` + ``frame-ancestors
    'none'``, which would block the preview modal's own PDF ``<iframe>`` —
    same-origin framing included. Narrowed to SELF here (never wider) for
    this one response, exactly as the Library's ``…/raw`` does;
    ``SecurityHeadersMiddleware`` applies its defaults with ``setdefault``,
    so these win.
    """
    safe = os.path.basename(filename.replace("\r", "").replace("\n", "").replace('"', "")) or "file"
    quoted = quote(safe)
    disposition = f'inline; filename="{safe}"' if quoted == safe else f"inline; filename*=utf-8''{quoted}"
    return {
        "Content-Disposition": disposition,
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
        "X-Frame-Options": "SAMEORIGIN",
        "Content-Security-Policy": "frame-ancestors 'self'; object-src 'none'; base-uri 'none'",
    }


@router.get("/sessions/{chat_id}/files/raw")
async def raw_session_file(
    chat_id: str,
    request: Request,
    path: str = Query(..., description="Session-relative file path, as returned by the listing."),
    user: dict = Depends(require_chat_access),
) -> Response:
    """Stream one session file INLINE for the browser to draw (images + PDF).

    The only route in this module that does not force an attachment, which is
    why it serves the closed ``_PREVIEW_INLINE_MEDIA`` set and nothing else,
    with the media type read out of that map rather than guessed from the
    file. Any other extension is 415 pointing at ``…/preview`` — this is a
    viewer, not a second download route.
    """
    user = _owned_session_or_404(request, chat_id, user)
    rel = _validate_rel_path(path)
    name = rel.rsplit("/", 1)[-1]
    media = _PREVIEW_INLINE_MEDIA.get(_preview_ext(name))
    if not media:
        raise HTTPException(
            status_code=415,
            detail=(
                f"no inline preview for '{name}' — "
                f"GET /api/chat/sessions/{chat_id}/files/preview?path=… describes what to show instead"
            ),
        )

    cfg = _chat_config(request)

    async def _harvested_inline() -> Response | None:
        """The harvested copy, drawn inline under the same closed media map
        the live paths use — the media type still comes from
        ``_PREVIEW_INLINE_MEDIA``, never from the stored row."""
        row = _harvested_row_for_path(chat_id, rel)
        if row is None:
            return None
        data = await _harvested_bytes(row)
        if data is None:
            return None
        return Response(content=data, media_type=media, headers=_inline_headers(name))

    upload = await asyncio.to_thread(_chat_upload_file, user["email"], chat_id, rel)
    if upload is not None:
        return DisconnectAwareFileResponse(path=str(upload), media_type=media, headers=_inline_headers(upload.name))

    if _files_source(cfg) == "engine":
        token = await _engine_token(user, chat_id)
        try:
            opened = await open_engine_download(
                base_url=_engine_base_url(cfg),
                chat_id=chat_id,
                path=rel,
                token=token,
                max_bytes=_MAX_PROXY_DOWNLOAD_BYTES,
                transport=_ENGINE_TRANSPORT,
            )
        except EngineFileTooLarge:
            raise HTTPException(status_code=413, detail="File exceeds the download size ceiling.") from None
        except EngineFilesUnavailable:
            harvested = await _harvested_inline()
            if harvested is not None:
                return harvested
            logger.warning("chat_session_files: engine raw unavailable for session %s", chat_id, exc_info=True)
            raise _engine_unavailable_502() from None
        if opened is None:
            harvested = await _harvested_inline()
            if harvested is not None:
                return harvested
            raise HTTPException(status_code=404, detail="file not found")
        iterator, handle = opened
        return StreamingResponse(
            iterator,
            media_type=media,
            headers=_inline_headers(name),
            background=BackgroundTask(handle.aclose),
        )

    try:
        resolved = _resolve_file_or_404(user["email"], chat_id, rel)
    except HTTPException:
        harvested = await _harvested_inline()
        if harvested is None:
            raise
        return harvested
    return DisconnectAwareFileResponse(
        path=str(resolved),
        media_type=media,
        headers=_inline_headers(resolved.name),
    )


_THUMBNAIL_EXTS: frozenset[str] = frozenset({"png", "jpg", "jpeg", "webp", "gif"})
_THUMBNAIL_MAX_SOURCE_BYTES = 25 * 1024 * 1024
_THUMBNAIL_GATE = ThumbnailGate()


@router.get("/sessions/{chat_id}/files/thumb")
async def thumbnail_session_file(
    chat_id: str,
    request: Request,
    path: str = Query(..., description="Session-relative image path, as returned by the listing."),
    user: dict = Depends(require_chat_access),
) -> Response:
    """A downscaled still WebP (at most 480 px a side) of one session image.

    Serves PNG, JPEG, WebP and GIF sources only. A source that is animated is
    415 (``animated``), one that cannot be decoded is 422, one over the byte
    or pixel ceiling is 413, and a saturated thumbnail queue is 503. The
    original is never returned in place of a thumbnail.
    """
    user = _owned_session_or_404(request, chat_id, user)
    rel = _validate_rel_path(path)
    name = rel.rsplit("/", 1)[-1]
    if _preview_ext(name) not in _THUMBNAIL_EXTS:
        raise HTTPException(status_code=415, detail=f"no thumbnail for '{name}' — only PNG, JPEG, WebP and GIF images")
    cfg = _chat_config(request)

    try:
        await _THUMBNAIL_GATE.acquire()
    except GateSaturated:
        raise HTTPException(
            status_code=503, detail="thumbnail service is busy, retry shortly", headers={"Retry-After": "5"}
        ) from None

    handed_over = False
    try:
        try:
            data = await _preview_bytes(user, chat_id, rel, cfg, max_bytes=_THUMBNAIL_MAX_SOURCE_BYTES)
        except _TooLargeToPreview:
            raise HTTPException(status_code=413, detail="image is too large to thumbnail") from None
        if data is None:
            raise HTTPException(status_code=404, detail="file not found")
        if len(data) > _THUMBNAIL_MAX_SOURCE_BYTES:
            raise HTTPException(status_code=413, detail="image is too large to thumbnail")
        handed_over = True
        try:
            webp = await _THUMBNAIL_GATE.run_held(lambda: make_thumbnail(data))
        except AnimatedImage:
            raise HTTPException(status_code=415, detail="animated") from None
        except ImageTooLarge:
            raise HTTPException(status_code=413, detail="image has too many pixels to thumbnail") from None
        except ThumbnailError:
            raise HTTPException(status_code=422, detail="image could not be decoded") from None
    finally:
        if not handed_over:
            _THUMBNAIL_GATE.release()
    stem = name.rsplit(".", 1)[0] or "image"
    return Response(content=webp, media_type="image/webp", headers=_inline_headers(stem + ".webp"))


@router.get("/sessions/{chat_id}/files/deck", response_model=DeckPreviewResponse)
async def deck_preview_manifest(
    chat_id: str,
    request: Request,
    path: str = Query(..., description="Session-relative file path, as returned by the listing."),
    key: str | None = Query(
        None,
        pattern=r"^[0-9a-f]{64}$",
        description="The key a previous call returned; lets a poll skip re-reading the file while it renders.",
    ),
    retry: bool = Query(
        False,
        description="Forget a recent failure of the host (can_retry) and render the deck again.",
    ),
    user: dict = Depends(require_chat_access),
) -> DeckPreviewResponse:
    """Render a deck's slides to images, or report the render's progress.

    The first call reads the file, hashes it, and starts a background render;
    polls that pass the returned ``key`` skip the read while it is rendering.
    """
    user = _owned_session_or_404(request, chat_id, user)
    rel = _validate_rel_path(path)
    name = rel.rsplit("/", 1)[-1]
    if _preview_ext(name) not in _DECK_SUFFIXES:
        raise HTTPException(status_code=415, detail=f"'{name}' is not a deck this preview can render")
    email = str(user.get("email") or "")

    # Only an in-progress poll skips the read: a finished answer re-reads the
    # file, so a deck deleted since the render stops serving its slides.
    if key is not None and deck_preview.read_ref(email, chat_id, rel) == key:
        known = _deck_state(chat_id, rel, name, key)
        if known is not None and known.status == "rendering":
            return known

    try:
        data = await _preview_bytes(user, chat_id, rel, _chat_config(request))
    except _TooLargeToPreview:
        return DeckPreviewResponse(
            status="too_large",
            path=rel,
            name=name,
            reason="This file is bigger than the preview limit.",
        )
    except HTTPException as exc:
        if exc.status_code == 404:
            await asyncio.to_thread(deck_preview.drop_ref, email, chat_id, rel)
        raise
    if data is None:
        await asyncio.to_thread(deck_preview.drop_ref, email, chat_id, rel)
        raise HTTPException(status_code=404, detail="file not found")

    new_key = deck_preview.deck_key(data)
    await asyncio.to_thread(deck_preview.write_ref, email, chat_id, rel, new_key)
    if retry:
        # Only unpublished (host) failures live here; a deck's own failure is
        # cached on disk and a retry would answer it again, as it should.
        _DECK_RECENT.pop(new_key, None)
    known = _deck_state(chat_id, rel, name, new_key)
    if known is not None:
        return known
    _schedule_deck_render(new_key, data, name)
    return _deck_state(chat_id, rel, name, new_key) or DeckPreviewResponse(
        status="rendering", path=rel, name=name, key=new_key, retry_after_ms=_DECK_POLL_MS
    )


@router.get(
    "/sessions/{chat_id}/files/deck/slide",
    response_class=_PngResponse,
    responses={200: {"content": {"image/png": {}}, "description": "One rendered slide."}},
)
async def deck_preview_slide(
    chat_id: str,
    request: Request,
    path: str = Query(..., description="Session-relative file path of the deck."),
    key: str = Query(..., pattern=r"^[0-9a-f]{64}$"),
    n: int = Query(..., ge=1, le=deck_preview.MAX_SLIDES),
    user: dict = Depends(require_chat_access),
) -> Response:
    """One rendered slide. Only for a key the caller resolved through a deck they own."""
    user = _owned_session_or_404(request, chat_id, user)
    rel = _validate_rel_path(path)
    if deck_preview.read_ref(str(user.get("email") or ""), chat_id, rel) != key:
        raise HTTPException(status_code=404, detail="slide not found")
    png = deck_preview.slide_path(key, n)
    if png is None:
        raise HTTPException(status_code=404, detail="slide not found")
    try:
        data = await asyncio.to_thread(png.read_bytes)
    except OSError:
        # The cache pruned this deck between the lookup and the read.
        raise HTTPException(status_code=404, detail="slide not found") from None
    headers = _inline_headers(f"slide-{n}.png")
    # Content-addressed: this URL can only ever mean these bytes.
    headers["Cache-Control"] = "private, max-age=86400, immutable"
    return _PngResponse(content=data, headers=headers)


@router.post("/sessions/{chat_id}/files/save-artefact", response_model=SaveArtefactResponse)
async def save_session_file_as_artefact(
    chat_id: str,
    body: SaveArtefactBody,
    request: Request,
    background_tasks: BackgroundTasks,
    user: dict = Depends(require_chat_access),
) -> SaveArtefactResponse:
    """Save one session-workspace file as a private single-file artifact.

    The copy outlives the session and shows up in your Library
    (``/library/{slug}``), exactly like a document dropped into the chat
    composer. 415 for file types the corpus cannot ingest; 413 above the
    corpus's per-file ceiling.
    """
    from src.corpus_allowlist import MAX_UPLOAD_BYTES, classify

    def _unsupported_type_415(filename: str) -> HTTPException:
        return HTTPException(
            status_code=415,
            detail=(f"'{filename}' is not a file type the Library can ingest. Download it instead."),
        )

    over_ceiling = HTTPException(
        status_code=413,
        detail=f"File exceeds the {MAX_UPLOAD_BYTES // 1024 // 1024} MB Library ceiling. Download it instead.",
    )

    user = _owned_session_or_404(request, chat_id, user)
    rel = _validate_rel_path(body.path)
    cfg = _chat_config(request)
    upload = await asyncio.to_thread(_chat_upload_file, user["email"], chat_id, rel)
    if upload is not None:
        name = rel.rsplit("/", 1)[-1]
        if classify(name) is None:
            raise _unsupported_type_415(name)
        if upload.stat().st_size > MAX_UPLOAD_BYTES:
            raise over_ceiling
        data = await asyncio.to_thread(upload.read_bytes)
    elif _files_source(cfg) == "engine":
        name = rel.rsplit("/", 1)[-1]
        # Classify before spending the engine round-trip.
        if classify(name) is None:
            raise _unsupported_type_415(name)
        token = await _engine_token(user, chat_id)
        try:
            data = await fetch_engine_file_bytes(
                base_url=_engine_base_url(cfg),
                chat_id=chat_id,
                path=rel,
                token=token,
                max_bytes=MAX_UPLOAD_BYTES,
                transport=_ENGINE_TRANSPORT,
            )
        except EngineFileTooLarge:
            raise over_ceiling from None
        except EngineFilesUnavailable:
            logger.warning("chat_session_files: engine fetch unavailable for session %s", chat_id, exc_info=True)
            raise _engine_unavailable_502() from None
        if data is None:
            raise HTTPException(status_code=404, detail="file not found")
    else:
        resolved = _resolve_file_or_404(user["email"], chat_id, rel)
        name = resolved.name
        if classify(name) is None:
            raise _unsupported_type_415(name)
        if resolved.stat().st_size > MAX_UPLOAD_BYTES:
            raise over_ceiling
        data = resolved.read_bytes()

    if not user.get("id"):
        raise HTTPException(status_code=403, detail="Saving to the Library requires a personal user account.")

    from app.corpus_ingest import create_single_file_artefact

    created = create_single_file_artefact(
        owner_id=user["id"],
        filename=name,
        data=data,
    )
    if not created:
        raise HTTPException(status_code=415, detail=f"'{name}' could not be saved as an artifact.")

    slug = (created.get("collection") or {}).get("slug") or ""
    from src.ingest.runner import ingest_file

    background_tasks.add_task(ingest_file, created["file_id"])
    logger.info(
        "chat_session_files: user=%s session=%s saved %s as artifact %s",
        user["email"],
        chat_id,
        rel,
        slug,
    )
    return SaveArtefactResponse(artefact_slug=slug, library_url=f"/library/{slug}")


class PublishSessionFileBody(BaseModel):
    path: str
    title: str | None = None
    visibility: str | None = None
    design_system: str | None = None
    content_system: str | None = None
    writing_style: str | None = None


_PUBLISHABLE_EXTS = ("html", "htm", "md", "markdown")


@router.post(
    "/sessions/{chat_id}/files/publish", status_code=201, response_model=ArtifactOut, response_model_exclude_unset=True
)
async def publish_session_file(
    chat_id: str,
    body: PublishSessionFileBody,
    request: Request,
    user: dict = Depends(require_chat_access),
) -> dict:
    """Publish a session-workspace ``.html``/``.md`` file as an Artifact —
    the chat Files panel's "Publish" action (spec §13, §19).

    Reuses the SAME byte-reading branches as
    :func:`save_session_file_as_artefact` above: this is the second consumer
    of a session file's raw bytes, not a new path into the engine or the
    local filesystem.
    """
    from app.api.artifacts import _service, _translate
    from app.artifacts.access import human_id
    from app.instance_config import artifacts_config, artifacts_limits
    from src.artifacts.errors import ArtifactError

    def _unsupported_type_415(filename: str) -> HTTPException:
        return HTTPException(
            status_code=415,
            detail=f"'{filename}' is not .html/.htm or .md/.markdown — Publish only accepts those.",
        )

    user = _owned_session_or_404(request, chat_id, user)
    rel = _validate_rel_path(body.path)
    cfg = _chat_config(request)
    max_bytes = artifacts_limits()["max_html_bytes"]

    upload = await asyncio.to_thread(_chat_upload_file, user["email"], chat_id, rel)
    if upload is not None:
        name = rel.rsplit("/", 1)[-1]
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if ext not in _PUBLISHABLE_EXTS:
            raise _unsupported_type_415(name)
        if upload.stat().st_size > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=(
                    f"File exceeds the {max_bytes / 1048576:g} MiB artifacts limit; split the document, "
                    "or ask an admin to raise artifacts.limits.max_html_bytes in /admin/server-config."
                ),
            )
        data = await asyncio.to_thread(upload.read_bytes)
    elif _files_source(cfg) == "engine":
        name = rel.rsplit("/", 1)[-1]
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if ext not in _PUBLISHABLE_EXTS:
            raise _unsupported_type_415(name)
        token = await _engine_token(user, chat_id)
        try:
            data = await fetch_engine_file_bytes(
                base_url=_engine_base_url(cfg),
                chat_id=chat_id,
                path=rel,
                token=token,
                max_bytes=max_bytes,
                transport=_ENGINE_TRANSPORT,
            )
        except EngineFileTooLarge:
            raise HTTPException(
                status_code=413,
                detail=(
                    f"File exceeds the {max_bytes / 1048576:g} MiB artifacts limit; split the document, "
                    "or ask an admin to raise artifacts.limits.max_html_bytes in /admin/server-config."
                ),
            ) from None
        except EngineFilesUnavailable:
            logger.warning("chat_session_files: engine fetch unavailable for session %s", chat_id, exc_info=True)
            raise _engine_unavailable_502() from None
        if data is None:
            raise HTTPException(status_code=404, detail="file not found")
    else:
        resolved = _resolve_file_or_404(user["email"], chat_id, rel)
        name = resolved.name
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        if ext not in _PUBLISHABLE_EXTS:
            raise _unsupported_type_415(name)
        if resolved.stat().st_size > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=(
                    f"File exceeds the {max_bytes / 1048576:g} MiB artifacts limit; split the document, "
                    "or ask an admin to raise artifacts.limits.max_html_bytes in /admin/server-config."
                ),
            )
        data = await asyncio.to_thread(resolved.read_bytes)

    if not user.get("id"):
        raise HTTPException(status_code=403, detail="Publishing requires a personal user account.")
    from app.auth.critical_actions import require_person_ok_to_publish

    await asyncio.to_thread(
        require_person_ok_to_publish, request, user, body.visibility, resource=f"chat_file:{chat_id}"
    )

    text = data.decode("utf-8", errors="replace")
    content = {"html": text} if ext in ("html", "htm") else {"markdown": text}

    def _publish() -> dict:
        # The artifact publish does blocking database and object-store
        # (boto3) I/O: it runs in a worker thread, never on the event loop,
        # where one slow upload would stall every other request on the
        # worker (review #9 / round 2, R6).
        svc_cfg = artifacts_config()
        svc = _service()
        try:
            pub = svc.create(
                actor={"id": user["id"]},
                title=body.title,
                content=content,
                visibility=body.visibility or svc_cfg["default_visibility"],
                instance_audience="shared",
                reader_menu=svc_cfg["reader_menu_default"],
                password=None,
                design_system_ref=body.design_system,
                content_system_ref=body.content_system,
                writing_style_ref=body.writing_style,
            )
        except ArtifactError as exc:
            raise _translate(exc) from exc
        log_safe(
            user_id=human_id({"id": user["id"]}),
            action="artifact.create",
            resource=pub["id"],
            params={"source": "chat_session_file", "chat_id": chat_id, "visibility": pub["visibility"]},
        )
        return pub

    return await asyncio.to_thread(_publish)
