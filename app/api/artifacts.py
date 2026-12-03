"""Artifacts — main-origin REST API (spec §13, plan Task 6).

**Postgres-only** (A3 PG-first ratchet). Every route resolves the service
through :func:`_service`, which builds ``src.artifacts.service.service()``
— itself resolving ``artifacts_repo()`` (PG-only) before anything else, so
on a DuckDB-backed instance the FIRST thing that happens is
``RequiresPostgresBackend``, translated by ``app/main.py`` into a typed
``501`` before any request body is even inspected. When the repo resolves
fine (Postgres) but the object store is not configured, :func:`_service`
turns that into a clean ``503`` — never an unhandled 500 either way.

Gates (spec §7 table, ``app.artifacts.access``):

- ``GET/POST /api/artifacts`` — any signed-in caller. A restricted
  ``AgentPrincipal`` may publish (``human_id()`` makes its person the owner,
  ``created_by_agent_id`` records the agent, and that agent alone then owns
  it); a data-app viewer credential may not. A restricted
  principal's list is narrowed to its live intersection plus what it
  published (``app.artifacts.access.restricted_principal_scope``).
- Everything under ``/{artifact_id}`` — ``require_artifact_level(...)``,
  which answers ``404 artifact_not_found`` (never ``403``) when the
  caller cannot see the row at all — the same existence non-leak as
  ``app/api/sharing.py``.
- ``/api/admin/artifacts/*`` lives in ``app/api/artifacts_admin.py``.
- Comment routes live in ``app/api/artifact_comments.py``.

Every handler is a plain ``def``: the service does blocking database and
object-store (boto3) I/O and CPU-bound diffing, so FastAPI must run it in
the thread pool rather than on the event loop, where one slow upload would
stall every other request on the worker (review #9).

``ArtifactError`` (``src/artifacts/errors.py``) is translated to
``HTTPException(status_code=exc.status, detail=exc.as_dict())`` at every
route — one mapping, reused by every surface that calls the service.
"""

from __future__ import annotations

import asyncio
import logging
import re
import threading
import time
from collections.abc import Callable, Iterable
from functools import partial
from dataclasses import dataclass
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, SkipValidation
from starlette.concurrency import run_in_threadpool

from app.api._people_search import find_people
from app.api.artifacts_models import (
    BrainOut,
    BrainUpdate,
    ArtifactAskContext,
    ArtifactCodeReview,
    ArtifactContentResponse,
    ArtifactContextResponse,
    ArtifactCover,
    ArtifactCreated,
    ArtifactDataResponse,
    ArtifactDataSettings,
    ArtifactDetail,
    ArtifactDiffJson,
    ArtifactEmbedCodesResponse,
    ArtifactFacetsResponse,
    ArtifactFilteredRun,
    ArtifactFilteredRunRequest,
    ArtifactImportAccepted,
    ArtifactImportStatus,
    ArtifactKnowledgeResponse,
    ArtifactLinksResponse,
    ArtifactListResponse,
    ArtifactNearbyResponse,
    ArtifactOut,
    ArtifactPageContext,
    ArtifactPeopleSearchResponse,
    ArtifactQueryResult,
    ArtifactReadsResponse,
    ArtifactRefreshQueued,
    ArtifactRelatedCreated,
    ArtifactReviewResponse,
    ArtifactReviewTrashRequest,
    ArtifactReviewTrashResponse,
    ArtifactSummarySuggestion,
    ArtifactTagsResponse,
    ArtifactTagsUpdateResponse,
    ArtifactVersion,
    ArtifactVersionPublished,
    ArtifactVersionsResponse,
    ArtifactVisitsResponse,
    ArtifactWebhook,
    ArtifactWebhooksResponse,
    DeliveryTestResult,
)
from app.artifacts import access as pub_access
from app.artifacts import links_view
from app.artifacts.access import human_id, require_agent_read_level, require_artifact_level
from app.artifacts.export_response import TempFileResponse
from app.auth.critical_actions import MAKE_PUBLIC, SHARE_WITH_EVERYONE, require_person_ok
from app.auth.dependencies import get_current_user
from app.auth.super_admin import super_admin_refusal
from app.cursor import MAX_INT4, MAX_OFFSET, decode_cursor, encode_cursor, raise_invalid_cursor
from app.observability.metrics import record_artifact_search
from app import instance_config
from src.artifacts import covers, lifecycle, page_tree, previews, semantic_search
from src.artifacts.access_ends import UNSET
from src.artifacts.data_reads import read_once_per_request
from src.artifacts.embeds import publish_notices
from src.artifacts.errors import ArtifactError
from src.artifacts.links import enqueue_index, snippet_html
from src.artifacts.service import RefChange, TrashRefused, public_webhook
from src.artifacts.topics import row_topics
from src.audit_helpers import log_safe
from src.repositories import RequiresPostgresBackend

log = logging.getLogger(__name__)

REVIEW_TRASH_RESULTS = ("trashed", "would_trash", "already_trashed", "forbidden", "not_found", "error")

router = APIRouter(
    prefix="/api/artifacts", tags=["artifacts"], dependencies=[Depends(pub_access.require_artifacts_enabled)]
)

# Built once at import time (ruff B008: a `Depends(...)` default must not be
# a function CALL) — same pattern as `require_chat_access` in
# `app/api/chat_session_files.py`.
_require_read = require_artifact_level("read")
_require_manage = require_artifact_level("manage")
_require_owner = require_artifact_level("owner")
#: The agent read surfaces (``/content``, ``/data/{name}``) only: also opens
#: a public link to a signed-in person, as the reader host does
#: (``app/artifacts/access.py::agent_read_level``).
_require_agent_read = require_agent_read_level("read")


def artifacts_config() -> dict:
    return instance_config.artifacts_config()


def _service() -> Any:
    """Resolve the service AS A DEPENDENCY — see module docstring.

    Not inside the handler body: FastAPI solves dependencies before it
    validates the request body, so a DuckDB-backed instance answers the
    typed ``501`` (or an unconfigured bucket the clean ``503``) before any
    field of the payload is even looked at.
    """
    from src.artifacts.service import service
    from src.artifacts.store import ArtifactsStoreUnavailable

    pub_access.ensure_artifacts_enabled()
    try:
        return service()
    except ArtifactsStoreUnavailable as exc:
        raise HTTPException(status_code=503, detail={"error": "storage_unavailable", "message": str(exc)}) from exc


def _translate(exc: ArtifactError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.as_dict())


def _refuse_status_filter(status: str | None) -> None:
    try:
        lifecycle.refuse_status_filter(status)
    except ArtifactError as exc:
        raise _translate(exc) from exc


def _actor(user: Any, *, level: str | None = None) -> dict:
    """The dict shape every ``ArtifactsService`` method takes as ``actor``.

    ``level`` (already resolved by ``require_artifact_level``) lets the
    service skip a second group/grant lookup — see
    ``ArtifactsService._level``.

    A restricted principal (agent / data-app viewer) also
    carries ``principal`` — the principal itself. The service then never
    applies the PERSON's authorship exceptions (their own hidden comments,
    their own version's summary) to it, and derives a missing ``level`` from
    the principal, never from the person behind it (review round 2, R1).
    """
    from app.auth.session_principal import PRINCIPAL_TYPES

    out: dict[str, Any] = {"id": human_id(user), "agent_id": getattr(user, "agent_id", None)}
    if isinstance(user, PRINCIPAL_TYPES):
        out["principal"] = user
    if isinstance(user, dict) and user.get("pat_kind") == "agent_pat":
        out["pat_kind"] = "agent_pat"
    if isinstance(user, dict) and "credential_surface" in user:
        out["credential_surface"] = user["credential_surface"]
    if level is not None:
        out["level"] = level
    return out


def _content_of(html: str | None, markdown: str | None, markdown_source: str | None) -> dict:
    has_html, has_markdown = html is not None, markdown is not None
    if has_html == has_markdown:
        raise HTTPException(
            status_code=400,
            detail={"error": "invalid_content", "message": "send exactly one of html or markdown"},
        )
    if has_html:
        out: dict[str, Any] = {"html": html}
        if markdown_source is not None:
            out["markdown_source"] = markdown_source
        return out
    return {"markdown": markdown}


class ArtifactErrorDetail(BaseModel):
    error: str
    message: str
    hint: str | None = None


class ArtifactErrorResponse(BaseModel):
    detail: ArtifactErrorDetail


class _DataSettingsFields(BaseModel):
    data_mode: Literal["none", "shared", "viewer"] | None = None
    data_identity_user_id: str | None = None
    refresh_min_interval_s: int | None = Field(
        default=None,
        le=MAX_INT4,
        description=(
            "Minimum seconds between refreshes. Must be at least the instance floor "
            "`artifacts.limits.min_refresh_interval_s` (60 by default); a lower value answers 400 `invalid_content`."
        ),
    )
    remote_allowed: bool | None = None
    public_snapshot_allowed: bool | None = None

    def fields(self) -> dict:
        return {k: v for k, v in self.model_dump().items() if v is not None}


class DataSettingsUpdate(_DataSettingsFields):
    certified_locks: dict[str, bool] | None = Field(
        default=None,
        description=(
            "Version locks of certified query entries, by query name: true keeps the entry on the version of its query "
            "that is certified now (already locked: no change), false removes the lock kept under that name, so the "
            "entry follows the newest certified version again. Names you leave out keep their state. A name the "
            "current version has no certified query entry for cannot be locked (422 `not_a_certified_entry`)."
        ),
    )


class CreateDataSettings(_DataSettingsFields):
    model_config = ConfigDict(extra="forbid")


class ArtifactCreate(BaseModel):
    title: str | None = Field(default=None, max_length=500)
    html: str | None = None
    markdown: str | None = None
    markdown_source: str | None = None
    visibility: Literal["instance", "public"] | None = None
    instance_audience: Literal["everyone", "shared"] | None = None
    # "Anyone who can open it may comment" / "Comments are visible to
    # everyone who can open it" — both on unless sent as false.
    comments_open: bool | None = None
    comments_visible: bool | None = None
    reader_menu: bool | None = None
    # The per-item deny-list (``src/artifacts/reader_menu.py``): item keys to
    # hide from the reader menu at creation. Omitted or ``null`` = the full
    # menu.
    reader_menu_hidden: list[str] | None = None
    password: str | None = None
    design_system: str | None = None
    content_system: str | None = Field(
        default=None,
        description=(
            "The content system this document follows, as 'agnes/<slug>@<n>' (built in) or "
            "'<store item id>@<version>' (from the Store). Recorded with the version and pinned by digest. "
            "Must be a document type; a writing style goes in writing_style."
        ),
    )
    writing_style: str | None = Field(
        default=None,
        description=(
            "The writing style this document follows, as 'agnes/<slug>@<n>' (built in) or "
            "'<store item id>@<version>' (from the Store). Recorded with the version and pinned by digest. "
            "Must be a writing style; a document type goes in content_system."
        ),
    )
    queries: list[dict] | dict | None = Field(
        default=None,
        description=(
            "Live-data bundle for this first version: a list of queries, or the object "
            '{"schema": 1, "fetches": [...], "queries": [...]} when it declares MCP tool fetches.'
        ),
    )
    data_settings: CreateDataSettings | None = Field(
        default=None,
        description=(
            "Live-data settings for the new artifact, the same fields as PUT /data-settings, applied through the "
            "same gate before the first version exists. Send remote_allowed=true with data_mode 'viewer' or "
            "'shared' to publish queries over remote tables in one call. Omitted, null or {} changes nothing."
        ),
    )
    actions: list[dict] | None = Field(
        default=None,
        description=(
            "Report actions for this first version: a list of {id, label, agent_id, task, inputs} "
            "(needs the report_actions switch)."
        ),
    )
    starter: Literal["report"] | None = Field(
        default=None,
        description=(
            "Start from an Artifact starter ('report'). Fills the design system and content system the instance "
            "recommends (when the caller can use them) and a skeleton document when no html or markdown is sent. "
            "Anything sent explicitly wins; design_system: null starts without a design system."
        ),
    )
    # Wave 3: the version's summary and keywords (``src/artifacts/summaries.py``
    # enforces the bounds and normalization; the loose caps here only stop an
    # absurd body before it reaches the service).
    summary: str | None = Field(default=None, max_length=4000)
    keywords: list[str] | None = Field(default=None, max_length=200)
    properties: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Flat map attached to this revision: text up to 2000 characters, numbers, true/false or lists of "
            "text; no null, no nesting, at most 50 keys. Omitted keeps the base revision's map, an object "
            "replaces it whole, {} clears it. Needs the artifact_knowledge_spaces switch."
        ),
    )
    cover: str | None = Field(
        default=None,
        description=(
            "Optional cover image as a base64 data URL (PNG, JPEG, WebP or GIF, at most 2 MB). "
            "Omitted, the cover is extracted from the document or generated."
        ),
    )
    parts: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Publish a composed version instead of html or markdown: {design: {system?: 'ds_<id>@<n>', bundle?: "
            "{...}, css?}, behaviour?: script, content: tagged HTML, data?: {name: JSON}}. Agnes assigns block "
            "ids, compiles one page and derives the Markdown reading representation. Needs the "
            "artifact_content_and_design_separation switch."
        ),
    )

    def content(self) -> dict:
        return _content_of(self.html, self.markdown, self.markdown_source)


class VersionSubmit(BaseModel):
    html: str | None = None
    markdown: str | None = None
    markdown_source: str | None = None
    title: str | None = Field(default=None, max_length=500)
    note: str | None = Field(default=None, max_length=500)
    base_version: int
    design_system: str | None = Field(
        default=None,
        description=(
            "The design system this version follows, as '<id-or-slug>@<n>' (stored as 'ds_<id>@<n>'). "
            "Omitted keeps the base version's design system; null removes it; a value replaces it."
        ),
    )
    content_system: str | None = Field(
        default=None,
        description=(
            "The content system this version follows, as 'agnes/<slug>@<n>' or '<store item id>@<version>'. "
            "Omitted keeps the base version's content system (re-verified against its pinned digest); "
            "null removes it; a value replaces it. Must be a document type."
        ),
    )
    writing_style: str | None = Field(
        default=None,
        description=(
            "The writing style this version follows, as 'agnes/<slug>@<n>' or '<store item id>@<version>'. "
            "Omitted keeps the base version's writing style (re-verified against its pinned digest); "
            "null removes it; a value replaces it. Must be a writing style."
        ),
    )
    queries: list[dict] | dict | None = Field(
        default=None,
        description=(
            "Live-data bundle for this version. Omitted or null keeps the base "
            "version's bundle (carried forward unchanged); [] removes it; a list, "
            'or the object {"schema": 1, "fetches": [...], "queries": [...]}, '
            "replaces it."
        ),
    )
    actions: list[dict] | None = Field(
        default=None,
        description=(
            "Report actions for this version: a list of {id, label, agent_id, task, inputs}, where task holds "
            "{alias} placeholders and inputs maps each alias to a query name of this version (needs the "
            "report_actions switch). Omitted or null keeps the base version's actions; [] removes them."
        ),
    )
    # Wave 3: the version's summary and keywords (``src/artifacts/summaries.py``
    # enforces the bounds and normalization; the loose caps here only stop an
    # absurd body before it reaches the service).
    summary: str | None = Field(default=None, max_length=4000)
    keywords: list[str] | None = Field(default=None, max_length=200)
    properties: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Flat map attached to this revision: text up to 2000 characters, numbers, true/false or lists of "
            "text; no null, no nesting, at most 50 keys. Omitted keeps the base revision's map, an object "
            "replaces it whole, {} clears it. Needs the artifact_knowledge_spaces switch."
        ),
    )
    require_head: bool = Field(
        default=True,
        description=(
            "Refuse with 409 base_not_head (naming head_version) when base_version is no "
            "longer the latest live version, so a publish that landed meanwhile is never "
            "overwritten. On by default; send false to publish on purpose from an older base."
        ),
    )
    parts: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Publish a composed version instead of html or markdown: {design: {system?: 'ds_<id>@<n>', bundle?: "
            "{...}, css?}, behaviour?: script, content: tagged HTML, data?: {name: JSON}}. Agnes assigns block "
            "ids, compiles one page and derives the Markdown reading representation. Needs the "
            "artifact_content_and_design_separation switch."
        ),
    )

    def content(self) -> dict:
        return _content_of(self.html, self.markdown, self.markdown_source)


class SummaryUpdate(BaseModel):
    """``PATCH .../versions/{n}/summary`` — only the fields sent change;
    ``summary: null`` (or empty) clears it, ``keywords: []`` clears those."""

    summary: str | None = Field(default=None, max_length=4000)
    keywords: list[str] | None = Field(default=None, max_length=200)
    # From ``POST .../summary/suggest``: saved unchanged, the summary is
    # stamped ``summary_source='llm'``; edited (or no token), ``'author'``.
    suggestion_token: str | None = Field(default=None, max_length=1000)


class SettingsUpdate(BaseModel):
    title: str | None = None
    status: Literal["draft", "final"] | None = None
    reader_menu: bool | None = None
    # The per-item deny-list (``src/artifacts/reader_menu.py``): the item
    # keys to hide from the reader menu. ``[]`` (falls through the ``v is
    # not None`` filter below unharmed, since ``[]`` is not ``None``) clears
    # it back to the full menu; an omitted key leaves it untouched.
    reader_menu_hidden: list[str] | None = None
    instance_audience: Literal["everyone", "shared"] | None = None
    everyone_ends_at: str | None = Field(
        default=None,
        description=(
            "When the Everyone audience's access ends (owner or Admin only): an ISO 8601 instant with an offset, "
            "in the future. Omitted leaves the stored end untouched, null removes it. 422 invalid_access_end, "
            "access_end_in_past or access_end_without_access."
        ),
    )
    comments_open: bool | None = None
    comments_visible: bool | None = None
    form_responses: bool | None = None
    readership_enabled: bool | None = None
    live_cursors: bool | None = None
    # Not a ``Literal`` (unlike ``status``/``instance_audience``): an invalid
    # value must reach the service so it comes back as the cataloged
    # ``422 invalid_presentation``, not FastAPI's generic validation error.
    presentation: str | None = None
    open_as: str | None = None
    # Only settable field where ``null`` and "omitted" differ (spec §2): an
    # explicit ``expires_at: null`` clears the status-bar expiry, an omitted
    # key leaves it untouched. Every other field already treats ``null`` as
    # "not sent" here, so only this one needs ``model_fields_set``.
    expires_at: str | None = None
    # Expiry-reminder settings (migration 0168, spec §1 Settings).
    # `expiry_reminder_days` and `expiry_reminder_agent_id` share the same
    # explicit-null convention as `expires_at`: an explicit `null` resets
    # (to the instance default, or clears the agent), an omitted key leaves
    # it untouched.
    expiry_reminder_days: int | None = None
    expiry_remind_editors: bool | None = None
    expiry_reminder_agent_id: str | None = None
    # "Ask Agnes" (migration 0170, spec §5.2): the artifact's opt-in and the
    # optional pinned agent (slug or id, resolved by the service; an explicit
    # `null` clears the pin, an omitted key leaves it untouched). Both are
    # refused with `409 artifact_chat_disabled` while `artifacts.chat.enabled`
    # is off; the pin also answers `403 chat_agent_not_owned` /
    # `422 invalid_chat_agent`.
    chat_enabled: bool | None = None
    chat_agent_id: str | None = None
    # Suggested questions (issue #2983): up to five one-line questions a
    # reader is offered as chips (a click prefills the composer). An empty list or an explicit `null` clears
    # them; an omitted key leaves them. `422 invalid_chat_questions` on a
    # bad list, `409 artifact_chat_disabled` while the switch is off.
    # `SkipValidation`: the shape is documented as `list[str]` (that is what
    # the OpenAPI schema says) but checked by `normalize_chat_questions`, so
    # a non-string element is the typed `invalid_chat_questions` the caller
    # can act on, not FastAPI's generic validation error.
    chat_suggested_questions: SkipValidation[list[str]] | None = None
    brain: bool | None = Field(
        default=None,
        description="With status final: whether the artifact also goes into the Brain. Only the owner or an admin can add it.",
    )
    brain_description: str | None = Field(
        default=None, description="What search shows about a Brain Artifact; replaces the head version's summary."
    )

    def fields(self) -> dict:
        result = {k: v for k, v in self.model_dump().items() if v is not None}
        if "expires_at" in self.model_fields_set and self.expires_at is None:
            result["expires_at"] = None
        if "expiry_reminder_days" in self.model_fields_set and self.expiry_reminder_days is None:
            result["expiry_reminder_days"] = None
        if "expiry_reminder_agent_id" in self.model_fields_set and self.expiry_reminder_agent_id is None:
            result["expiry_reminder_agent_id"] = None
        if "chat_agent_id" in self.model_fields_set and self.chat_agent_id is None:
            result["chat_agent_id"] = None
        if "chat_suggested_questions" in self.model_fields_set and self.chat_suggested_questions is None:
            result["chat_suggested_questions"] = None
        if "everyone_ends_at" in self.model_fields_set and self.everyone_ends_at is None:
            result["everyone_ends_at"] = None
        return result


class AuthHeaderIn(BaseModel):
    name: str = Field(description="Authorization, or an X-<Name> header; reserved Agnes and proxy names are refused.")
    value: str = Field(description="The header value, e.g. 'Bearer <key>'. Stored encrypted, never returned.")


class WebhookCreate(BaseModel):
    url: str
    #: Omitted = read, version and comment; ``expiry`` is opt-in only.
    events: list[str] | None = None
    auth_header: AuthHeaderIn | None = Field(
        default=None,
        description="One request header added to every delivery and test send (e.g. Authorization). "
        "Needs the server's vault key; the value is never returned.",
    )


class VisibilityUpdate(BaseModel):
    visibility: Literal["instance", "public"]
    password: str | None = Field(
        default=None,
        description="Reader password set in the same write; only with visibility 'public'. Omit to keep the current one.",
    )
    ends_at: str | None = Field(
        default=None,
        description=(
            "When the public link's access ends: an ISO 8601 instant with an offset, in the future. Omitted leaves "
            "the stored end untouched, null removes it; it is removed too when the artifact stops being public. "
            "422 invalid_access_end, access_end_in_past or access_end_without_access."
        ),
    )


class PasswordUpdate(BaseModel):
    password: str


class CoverUpdate(BaseModel):
    image: str = Field(description="The cover image as a base64 data URL (PNG, JPEG, WebP or GIF, at most 2 MB).")


class RelatedAdd(BaseModel):
    target: str = Field(min_length=1, max_length=2000, description="Artifact id, share id or link.")


class HeadUpdate(BaseModel):
    mode: Literal["latest", "pinned"]
    number: int | None = None


# ---------------------------------------------------------------------------
# collection (no artifact_id yet)
# ---------------------------------------------------------------------------
ListView = Literal["mine", "shared", "all", "instance"]
ListSort = Literal["updated", "created", "opens", "title", "relevance", "spaces_first"]
ORIGIN_PATTERN = r"^[a-z][a-z0-9_]{0,31}$"


def _normalized_tag_or_400(tag: str) -> str:
    from src.repositories.artifact_user_tags_pg import InvalidTag, normalize_tag

    try:
        return normalize_tag(tag)
    except InvalidTag as exc:
        raise HTTPException(status_code=400, detail={"error": "invalid_tag", "message": str(exc)}) from exc


def _normalized_keyword_or_400(keyword: str) -> str:
    from src.artifacts.summaries import normalize_keywords
    from src.artifacts.topics import normalize_topic

    try:
        normalized = normalize_keywords([keyword], allow_generic=True) or []
    except ArtifactError as exc:
        raise _translate(exc) from exc
    topic = normalize_topic(normalized[0]) if normalized else None
    return topic or keyword


def _list_filters(
    user: Any,
    *,
    view: str,
    tag: str | None,
    keyword: str | None,
    watching: bool,
    made_by_agents: bool,
    origin: str | None = None,
) -> dict:
    if origin is not None:
        if origin != "brain":
            try:
                page_tree.require_enabled()
            except ArtifactError as exc:
                raise _translate(exc) from exc
        if not re.fullmatch(ORIGIN_PATTERN, origin):
            raise HTTPException(
                status_code=422,
                detail={"error": "invalid_origin", "message": "origin is a lowercase slug such as person or agent"},
            )
    scope = pub_access.restricted_principal_scope(user)
    sees_every_artifact = pub_access.admin_sees_every_artifact(user)
    if view == "instance" and not sees_every_artifact:
        if pub_access.admin_level_withheld(user):
            raise super_admin_refusal(
                "With super admin mode on, only a super admin sees every artifact on this instance."
            )
        if pub_access.admin_level_narrowed(user):
            raise HTTPException(
                status_code=403,
                detail={"error": "admin_required", "message": pub_access.narrowed_admin_message(user)},
            )
        raise HTTPException(
            status_code=403,
            detail={"error": "admin_required", "message": "the instance-wide view is for admins"},
        )
    if scope is not None and (tag or watching or made_by_agents):
        raise HTTPException(
            status_code=400,
            detail={
                "error": "person_only_filter",
                "message": "labels, watching and made-by-my-agents are the person's own state, "
                "not available to an agent or shared-session credential",
            },
        )
    uid = human_id(user)
    out: dict = {
        "group_ids": pub_access._group_ids(uid),
        "include_everyone": pub_access._reaches_everyone(uid),
        "view": view,
        "is_admin": sees_every_artifact,
        "tag": _normalized_tag_or_400(tag) if tag else None,
        "keyword": _normalized_keyword_or_400(keyword) if keyword else None,
        "watching": watching,
        "made_by_agents": made_by_agents,
        "origin": origin,
        "brain_ids": _readable_brain_ids(user),
    }
    if scope is not None:
        out["principal_ids"], out["principal_agent_id"] = scope
    return out


def _readable_brain_ids(user: Any) -> frozenset[str]:
    from src.brain_pages.access import readable_brain_ids

    return readable_brain_ids(user)


#: Artifact fields only a manager (owner / Editor / admin) sees: who an expiry
#: reminder goes to, and whose agent lends the "Ask Agnes" companion its
#: instructions, are the managers' business, not a Reader's. Dropped (not
#: nulled) so the response omits them rather than reading as "unset". The
#: chat opt-in itself (`chat_enabled`) and `chat_available` stay visible to
#: every reader: the reader-side surfaces decide on them.
_MANAGER_ONLY_FIELDS = ("expiry_reminder_agent_id", "expiry_remind_editors", "chat_agent_id", "chat_agent_name")


def _drop_manager_only(row: dict) -> None:
    for key in _MANAGER_ONLY_FIELDS:
        row.pop(key, None)


def _principal_row(principal: Any, row: dict, *, opens_for_all: bool = False) -> dict:
    """A list row as a restricted principal may see it (review round 2, R1).

    ``list_view`` computes its per-row projections for the PERSON (``uid``):
    open-comment counts that include the person's own hidden threads and
    their Editor rights, readership numbers gated on those rights, their
    private tags, their groups and their watches. The principal gets the
    projections its OWN level allows and none of the person's private
    state."""
    out = dict(row)
    level = pub_access.effective_level(principal, out)
    if not pub_access.may_see_all_comments(level, out):
        out["open_comments"] = 0
    out["capabilities"] = {
        **out["capabilities"],
        "edit": pub_access.at_least(level, "manage"),
        "share": False,
    }
    if not pub_access.at_least(level, "manage"):
        if not opens_for_all:
            out["opens_total"] = out["opens_unique"] = None
        _drop_manager_only(out)
    out["my_tags"] = []
    out["via_group_ids"] = []
    out["i_watch"] = False
    # A direct grant and its "New" badge are the PERSON's own sharing state
    # (spec §1), not the restricted principal's — same redaction as the
    # groups/tags/watch above.
    out["shared_directly"] = False
    out["new_for_me"] = False
    return out


@router.get("", response_model=ArtifactListResponse, response_model_exclude_unset=True)
@read_once_per_request
def list_artifacts(
    background: BackgroundTasks,
    response: Response,
    view: ListView = "all",
    status: Literal["draft", "final", "trashed"] | None = None,
    q: str | None = Query(default=None, max_length=200),
    tag: str | None = Query(default=None, max_length=200),
    keyword: str | None = Query(default=None, max_length=200),
    owner: str | None = Query(default=None, max_length=200),
    agent: str | None = Query(default=None, max_length=200),
    id: str | None = Query(default=None, max_length=200),
    origin: str | None = Query(default=None),
    made_by_agents: bool = False,
    report: bool = False,
    watching: bool = False,
    has_live_data: bool | None = None,
    include_trashed: bool = True,
    space: str | None = Query(default=None, max_length=200),
    is_space: bool | None = None,
    in_brain: bool | None = None,
    sort: ListSort | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=MAX_OFFSET),
    user: Any = Depends(get_current_user),
    svc: Any = Depends(_service),
) -> dict:
    """One page of the caller's artifacts list.

    ``view``: ``mine`` (owned), ``shared`` (readable through a group grant, a
    Commenter/Editor role or instance-wide visibility, not owned), ``all``
    (both — the default), ``instance`` (every artifact; admins only, or super
    admins while super admin mode is on: ``403 super_admin_required`` for a
    Content admin, ``403 admin_required`` for anyone else). ``q`` searches title, owner name/email, the caller's own
    tags, the head version's summary and keywords and the text of the head
    document, ranked by relevance unless ``sort`` says otherwise (each row
    then carries ``search_snippet``). With the ``better_search`` switch on and
    a search ranked by relevance, the response adds ``search_mode``:
    ``semantic`` when the configured embedding model ranked the results by
    meaning (each row may then carry ``best_section``
    ``{heading, snippet, page_id, page_title, section_id, revision,
    section_sha256, address_unavailable}``, ``page_id`` null for the home
    document; the section address (``section_id`` at ``revision``, read through
    the Page section routes with page ``home`` for the home document) is set only
    when the caller may read the retained source and the index matches the
    current revision, else ``address_unavailable`` names the reason; for the
    first five results the re-ranking model picks the best section among up to
    eight matching passages;
    paging covers at most 200 results and ``reranked`` says whether the
    re-ranking model reordered them and ``search_stats`` what the search did:
    ``dimensions``, ``candidates`` and, for a stage that ran, ``reread``,
    ``vectors_compared`` rounded down to two significant digits and
    ``compare_ms``, both left out below 100 vectors), ``degraded`` when it fell back to
    word matching, and ``partial`` is true when the search deadline cut or
    skipped a stage (re-ranking, snippets, or the meaning ranking itself),
    and an admin's response carries a ``Server-Timing`` header with the time
    each stage took, wall clock and thread CPU (``<stage>_cpu``), in ms;
    ``tag`` filters to one
    of the caller's tags, ``keyword`` to one keyword of the head version.
    ``owner`` is an exact ``owner_user_id`` filter (unlike ``q``, which only
    ORs an owner name/email substring in with other fields) — an unknown id,
    or one whose artifacts are not visible to the caller, returns the same
    empty page as any other filter that matches nothing, never a 404.
    Each row adds ``owner_name``, ``owner_email``, ``via_group_ids``,
    ``open_comments``, ``opens_total``/``opens_unique``
    (``null`` unless readership is on and the caller may see it; with the
    ``open_counts`` switch on, set on every row for every caller),
    ``my_tags`` and ``head_summary``/``head_keywords``/``head_summary_source``,
    ``head_topics`` (up to two normalized topics), ``all_topics`` (every one), ``access_label`` and
    ``created_by_agent_name``. ``keyword`` matches the normalized topic;
    ``agent`` is an exact creating-agent id, ``made_by_agents`` keeps the
    caller's own artifacts made by an agent, ``watching`` the ones the
    caller watches. ``report=true`` keeps only reports: artifacts whose
    current version holds at least one query bound to an approved metric or
    a certified query; each row's ``verifiable_numbers`` counts those bound
    queries (0 when the metric governance switch is off, in which case
    ``report`` is ignored). ``id`` is an exact artifact id, still subject to the
    caller's visibility. A restricted principal gets ``400 person_only_filter``
    for ``tag``, ``watching`` and ``made_by_agents``. ``origin`` keeps one
    origin (``person``, ``agent``, ``confluence``, ``notion``); it answers
    ``404 confluence_import_disabled`` while the ``confluence_import`` switch is off.
    With Spaces on, ``space`` keeps the members of one space (each still under
    its own access) and ``is_space`` keeps or drops spaces; each row adds
    ``is_space``, ``space_member_count`` (every member that isn't trashed,
    including the ones the caller can't open), ``space_locked_count`` (how many
    of those the caller can't open), ``space_preview`` (the titles of a space's
    first three members the caller can read, in the space's order),
    ``space_preview_items`` (the same members as ``{id, title, thumb}``, ``thumb``
    set under the same rules as a row's own) and
    ``spaces`` (the spaces it sits in that the caller can read, as ``{id, title}``).
    ``in_brain=true`` keeps the Brain Artifacts (Final artifacts added to the Brain) and ``false``
    the rest; Brain Artifacts rank above equal matches, and each row adds ``brain_state``.
    """
    route_wall = time.perf_counter()
    route_cpu = time.thread_time()
    _refuse_status_filter(status)
    uid = human_id(user)
    scope = pub_access.restricted_principal_scope(user)
    searching = bool(q and q.strip())
    sort = sort or ("relevance" if searching else "updated")
    if sort == "spaces_first" and not _spaces_on():
        sort = "updated"
    semantic = semantic_search.applies(q, sort)
    if searching and not semantic and svc.repo.has_stale_index():
        enqueue_index()
    filters = _list_filters(
        user, view=view, tag=tag, keyword=keyword, watching=watching, made_by_agents=made_by_agents, origin=origin
    )
    if space and _spaces_on() and not _readable_space(user, svc, space):
        return {"data": [], "total": 0, "limit": limit, "offset": offset, "view": view}
    governed = instance_config.get_metric_governance_enabled()
    from app.switches import switch_value

    opens_for_all = bool(switch_value("open_counts"))
    list_kwargs = {
        "report": report and governed,
        "opens_for_all": opens_for_all,
        "status": status,
        "include_trashed": include_trashed,
        "has_live_data": has_live_data,
        "owner": owner,
        "agent": agent,
        "artifact_id": id,
        "space": space if _spaces_on() else None,
        "is_space": is_space if _spaces_on() else None,
        "in_brain": in_brain,
        **filters,
    }
    outcome = None
    before_ms = (time.perf_counter() - route_wall) * 1000
    if semantic:
        outcome = semantic_search.search(svc, user, q=q or "", limit=limit, offset=offset, list_kwargs=list_kwargs)
        rows, total = outcome.rows, outcome.total
        if outcome.refresh_index:
            background.add_task(semantic_search.refresh_stale_index, svc.repo)
    else:
        rows, total = svc.repo.list_view(uid, q=q, sort=sort, limit=limit, offset=offset, **list_kwargs)
    from app.instance_config import artifact_chat_enabled

    is_admin = pub_access.admin_sees_every_artifact(user)
    ask_agnes = artifact_chat_enabled()
    from src.artifacts import brain as brain_rules

    brain_on = brain_rules.available() and scope is None
    public_links = artifacts_config().get("external_access") != "deny"
    _prefetch_audience(rows)
    _brain_access_labels(rows)
    for row in rows:
        signed_in_label = row.pop("signed_in_access_label", None)
        if not public_links and row.get("access_label") == "public" and signed_in_label:
            row["access_label"] = signed_in_label
        row.update(covers.cover_fields(previews.apply_rendered(dict(row), audience=previews.MEMBER)))
        row["verifiable_numbers"] = int(row.get("verifiable_numbers") or 0) if governed else 0
        row["head_topics"] = row_topics(row.get("head_keywords"))
        row["all_topics"] = row_topics(row.get("head_keywords"), limit=None)
        row["search_snippet"] = snippet_html(row.get("search_snippet"))
        # ``caller_edits`` is the PERSON's Editor-or-better on the row (the
        # repository's ``_EDITS``); a restricted principal is narrowed again
        # by its own level in ``_principal_row`` — the same manage-or-better
        # rule the detail applies to its ``effective_level``. A row that does
        # not say fails CLOSED: the fields are dropped, never shown by default.
        edits = bool(row.pop("caller_edits", False))
        row["capabilities"] = {
            "edit": edits,
            "share": is_admin or row.get("owner_user_id") == uid,
            "ask_agnes": ask_agnes,
            "public_links": public_links,
        }
        row["can_add_to_brain"] = brain_on and (is_admin or row.get("owner_user_id") == uid)
        if not edits:
            _drop_manager_only(row)
    if _spaces_on():
        _add_space_fields(user, rows, svc)
    _add_thumbs(user, rows, svc)
    for row in rows:
        previews.drop_fields(row)
    if scope is not None:
        rows = [_principal_row(user, row, opens_for_all=opens_for_all) for row in rows]
    body = {
        "data": [svc._decorated(row) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
        "view": view,
    }
    if outcome is not None:
        body["search_mode"] = outcome.mode
        body["partial"] = outcome.partial
        record_artifact_search(outcome.mode, outcome.partial)
        if outcome.mode == semantic_search.SEMANTIC:
            body["reranked"] = outcome.reranked
            body["search_stats"] = outcome.stats
        if is_admin:
            response.headers["Server-Timing"] = semantic_search.server_timing(
                {
                    **outcome.stages,
                    "before": before_ms,
                    "route": (time.perf_counter() - route_wall) * 1000,
                    "route_cpu": (time.thread_time() - route_cpu) * 1000,
                }
            )
    return body


def _add_thumbs(user: Any, rows: list[dict], svc: Any) -> None:
    from app.artifacts.access import effective_levels
    from src.artifacts import thumbs

    for row in rows:
        row["thumb"] = None
    if not rows or not thumbs.enabled():
        return
    stored = [row for row in rows if thumbs.stored_source(row) in thumbs.STORED_SOURCES]
    if not stored:
        return
    levels = effective_levels(user, {row["id"]: row for row in stored}, repo=svc.repo)
    thumbs.thumb_fields(user, stored, levels)


def _spaces_on() -> bool:
    from src.artifacts.spaces import reader_enabled

    return reader_enabled()


SPACE_PREVIEW_SIZE = 3


def _add_space_fields(user: Any, rows: list[dict], svc: Any) -> None:
    from app.artifacts.access import effective_levels
    from src.repositories import artifact_spaces_repo

    summary = artifact_spaces_repo().list_summaries([row["id"] for row in rows])
    parent_ids = {space for ids in summary["memberships"].values() for space in ids}
    member_ids = {member for ids in summary["counts"].values() for member in ids}
    related = svc.repo.get_many(sorted(parent_ids | member_ids)) if parent_ids or member_ids else {}
    live = {key: row for key, row in related.items() if row.get("status") != "trashed"}
    keys = sorted(live)
    levels: dict[str, str | None] = {}
    for start in range(0, len(keys), 1000):
        chunk = {key: live[key] for key in keys[start : start + 1000]}
        levels.update(effective_levels(user, chunk, repo=svc.repo))

    def readable(artifact_id: str) -> bool:
        return artifact_id in live and levels.get(artifact_id) is not None

    for row in rows:
        row["is_space"] = row["id"] in summary["spaces"]
        members = [member for member in summary["counts"].get(row["id"], []) if member in live]
        opened = [member for member in members if readable(member)]
        row["space_member_count"] = len(members) if row["is_space"] else None
        row["space_locked_count"] = len(members) - len(opened) if row["is_space"] else None
        row["space_preview"] = (
            [str(live[member].get("title") or "Untitled artifact") for member in opened[:SPACE_PREVIEW_SIZE]]
            if row["is_space"]
            else None
        )
        row["space_preview_items"] = (
            [
                {"id": member, "title": str(live[member].get("title") or "Untitled artifact"), "thumb": None}
                for member in opened[:SPACE_PREVIEW_SIZE]
            ]
            if row["is_space"]
            else None
        )
        row["spaces"] = [
            {"id": space, "title": str(live[space].get("title") or "Untitled space")}
            for space in summary["memberships"].get(row["id"], [])
            if readable(space)
        ]
    _add_member_thumbs(user, [item for row in rows for item in row["space_preview_items"] or []], svc, levels)


def _prefetch_audience(rows: list[dict]) -> None:
    from src.artifacts.audience import prefetch_ended_targets

    prefetch_ended_targets(str(row["id"]) for row in rows if row.get("data_mode") == "shared")


_BRAIN_ACCESS_LABEL = {"everyone": "everyone", "groups": "selected", "private": "only_owner"}


def _brain_access_labels(rows: list[dict]) -> None:
    from app.auth.system_users import is_brain_artifact
    from src.brain_pages.access import brain_sharings

    brain_rows = [row for row in rows if is_brain_artifact(row)]
    if not brain_rows:
        return
    found = brain_sharings(str(row["id"]) for row in brain_rows)
    for row in brain_rows:
        label = _BRAIN_ACCESS_LABEL[found[str(row["id"])]["level"]]
        row["access_label"] = label
        row["signed_in_access_label"] = label


def _add_member_thumbs(user: Any, items: list[dict], svc: Any, levels: dict[str, str | None]) -> None:
    from src.artifacts import thumbs

    if not items or not thumbs.enabled():
        return
    summaries = thumbs.summaries_for(item["id"] for item in items)
    ids = sorted(summaries)
    if not ids:
        return
    heads: dict[str, dict] = {}
    for start in range(0, len(ids), 1000):
        heads.update(svc.repo.get_many_with_heads(ids[start : start + 1000]))
    _prefetch_audience(list(heads.values()))
    covered = [thumbs.index_cover_row(row) for row in heads.values()]
    stored = [row for row in covered if thumbs.stored_source(row) in thumbs.STORED_SOURCES]
    thumbs.thumb_fields(user, stored, levels, summaries=summaries)
    found = {row["id"]: row.get("thumb") for row in stored}
    for item in items:
        item["thumb"] = found.get(item["id"])


def _readable_space(user: Any, svc: Any, space: str | None) -> bool:
    if not space:
        return True
    from app.artifacts.access import effective_level
    from src.repositories import artifact_spaces_repo

    artifact = svc.repo.get(space)
    if artifact is None or artifact.get("status") == "trashed" or artifact_spaces_repo().get(space) is None:
        return False
    return effective_level(user, artifact) is not None


@router.get("/facets", response_model=ArtifactFacetsResponse, response_model_exclude_unset=True)
def list_facets(
    view: ListView = "all",
    status: Literal["draft", "final", "trashed"] | None = None,
    q: str | None = Query(default=None, max_length=200),
    tag: str | None = Query(default=None, max_length=200),
    keyword: str | None = Query(default=None, max_length=200),
    owner: str | None = Query(default=None, max_length=200),
    agent: str | None = Query(default=None, max_length=200),
    origin: str | None = Query(default=None),
    made_by_agents: bool = False,
    report: bool = False,
    watching: bool = False,
    has_live_data: bool | None = None,
    include_trashed: bool = True,
    space: str | None = Query(default=None, max_length=200),
    is_space: bool | None = None,
    user: Any = Depends(get_current_user),
    svc: Any = Depends(_service),
) -> dict:
    """Counts for the list's sidebar, over exactly the rows ``GET /api/artifacts`` would page.

    Takes the same filters as the list. Every count (topics, owners, agents,
    ``made_by_my_agents``, ``my_labels``, ``total``) honours all of them; the
    ``status`` counts ignore ``status`` and ``include_trashed`` so every state
    shows at once. Topics are the head version's keywords, normalized, top 20,
    counted per distinct artifact. ``my_labels`` is the caller's private labels
    and is ``null`` for an agent or shared-session credential. ``report`` keeps
    only reports, as on the list. ``origins`` counts each origin over the same
    rows except that it ignores ``origin``; it is absent while the
    ``confluence_import`` switch is off. ``spaces`` does the same for
    ``space``: rows per space the caller can read, as ``{space, title, count}``,
    absent while Spaces are off.
    """
    _refuse_status_filter(status)
    uid = human_id(user)
    filters = _list_filters(
        user, view=view, tag=tag, keyword=keyword, watching=watching, made_by_agents=made_by_agents, origin=origin
    )
    if space and _spaces_on() and not _readable_space(user, svc, space):
        space = "-unreadable-"
    facets = svc.repo.list_view_facets(
        uid,
        report=report and instance_config.get_metric_governance_enabled(),
        q=q,
        status=status,
        include_trashed=include_trashed,
        has_live_data=has_live_data,
        owner=owner,
        agent=agent,
        space=space if _spaces_on() else None,
        is_space=is_space if _spaces_on() else None,
        count_spaces=_spaces_on(),
        **filters,
    )
    if not page_tree.enabled():
        facets.pop("origins", None)
    if not lifecycle.status_enabled():
        facets["status"] = {**facets["status"], "draft": None, "final": None}
    space_counts = facets.pop("spaces", [])
    if _spaces_on():
        facets["spaces"] = _readable_space_counts(user, svc, _with_chosen_space(space_counts, space))
    return facets


def _with_chosen_space(counts: list[dict], space: str | None) -> list[dict]:
    if not space or space == "-unreadable-" or any(row["space"] == space for row in counts):
        return counts
    return [*counts, {"space": space, "count": 0}]


def _readable_space_counts(user: Any, svc: Any, counts: list[dict]) -> list[dict]:
    from app.artifacts.access import effective_levels
    from src.repositories import artifact_spaces_repo

    ids = sorted({row["space"] for row in counts})
    if not ids:
        return []
    spaces = artifact_spaces_repo().list_summaries(ids)["spaces"]
    live = {key: row for key, row in svc.repo.get_many(ids).items() if row.get("status") != "trashed" and key in spaces}
    levels = effective_levels(user, live, repo=svc.repo) if live else {}
    shown = [
        {
            "space": row["space"],
            "title": str(live[row["space"]].get("title") or "Untitled space"),
            "count": row["count"],
        }
        for row in counts
        if levels.get(row["space"]) is not None
    ]
    return sorted(shown, key=lambda x: (-x["count"], x["title"].lower(), x["space"]))


@router.get("/tags", response_model=ArtifactTagsResponse, response_model_exclude_unset=True)
def list_my_tags(user: Any = Depends(get_current_user), svc: Any = Depends(_service)) -> dict:
    """The caller's own artifact tags with how many artifacts carry each.

    Tags are private: this only ever returns the caller's labels. The
    ``_service`` dependency runs first so a DuckDB-backed instance answers
    the same typed ``501`` as every other artifacts route.
    """
    from src.repositories import artifact_user_tags_repo

    uid = pub_access.require_person(user)
    return {"data": artifact_user_tags_repo().list_tags(uid)}


@router.get("/people", response_model=ArtifactPeopleSearchResponse, response_model_exclude_unset=True)
def search_people(
    q: str = Query(...),
    limit: int = Query(default=10, ge=1, le=10),
    user: Any = Depends(get_current_user),
) -> dict:
    """Type-ahead search backing the "Add person" sharing picker (spec §1).

    Any signed-in human. Gated on ``artifacts.enabled`` like
    ``mint_embed_codes`` above (``404 artifacts_disabled`` when the feature
    is off) rather than through ``_service`` — this route needs no artifact
    service, only ``users_repo()``, which fails clean with the typed ``501``
    on a DuckDB-backed instance on its own. ``q`` must be 2-64 characters
    after trimming, else ``422 invalid_query``. ``limit`` defaults to and is
    capped at 10. CLI and MCP callers add a person by email directly and
    never need this endpoint — see the ``_EXEMPT`` entry in
    ``tests/test_documentation_api_triple_surface.py``.
    """
    from app import instance_config

    if not instance_config.artifacts_config().get("enabled"):
        raise HTTPException(status_code=404, detail={"error": "artifacts_disabled"})
    uid = pub_access.require_person(user)
    return {"data": find_people("artifact-people-search", uid, q, limit)}


def _review_scope(user: Any) -> dict:
    uid = human_id(user)
    out: dict = {
        "group_ids": pub_access._group_ids(uid),
        "include_everyone": pub_access._reaches_everyone(uid),
        "is_admin": pub_access.admin_sees_every_artifact(user),
        "brain_ids": _readable_brain_ids(user),
    }
    scope = pub_access.restricted_principal_scope(user)
    if scope is not None:
        out["principal_ids"], out["principal_agent_id"] = scope
    return out


def _review_service() -> Any:
    _require_better_search("Content review is off on this instance")
    return _service()


@router.get("/review", response_model=ArtifactReviewResponse, response_model_exclude_unset=True)
def review_artifacts(
    origin: str | None = Query(default=None, min_length=1, max_length=32),
    space: str | None = Query(default=None, min_length=1, max_length=200),
    owner_inactive: bool | None = None,
    older_than_days: int | None = Query(default=None, ge=0, le=36500),
    max_inbound_links: int | None = Query(default=None, ge=0, le=100000),
    q: str | None = Query(default=None, min_length=1, max_length=200),
    sort: Literal["oldest", "newest", "inbound", "opens", "title"] = "oldest",
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=MAX_OFFSET),
    cursor: str | None = Query(default=None, max_length=200),
    user: Any = Depends(get_current_user),
    svc: Any = Depends(_review_service),
) -> dict:
    """Content review: the artifacts you may read, with the signals that help decide what to keep.

    Every row carries ``origin``, ``owner`` ``{id, name, active}``, the readable
    ``spaces`` it is in, ``original_updated_at`` (imports),
    ``last_edit_in_agnes`` (null for an untouched import; for an artifact made
    here the latest of the home document and its Pages),
    ``effective_updated_at`` and its ``age_bucket``, ``inbound_references``
    (references found in the home documents of other artifacts you may read;
    Pages are not scanned, so zero does not prove nothing links here),
    ``related_links``, ``opens_180d`` ``{total, unique}`` (null where you may
    not see the readership), ``same_title`` ``{count, ids, truncated}`` (other
    readable artifacts with the same title) and ``can_trash``. Filters:
    ``origin`` (read from the artifact, without needing the Confluence import),
    ``space`` (a Space you may read; any other id gives an empty result),
    ``owner_inactive``, ``older_than_days`` (artifacts of unknown age are left
    out), ``max_inbound_links`` and ``q`` (title only). Counts always use every
    artifact you may read, whatever the filters. ``summary`` counts every
    filtered row, also when ``offset`` is past the end; ``sort`` is
    ``oldest`` (default), ``newest``, ``inbound`` (fewest first), ``opens``
    (fewest first, hidden counts last) or ``title``, each ending on the id.
    ``has_more`` says whether more rows follow; pass ``next_cursor`` back as
    ``cursor`` for the next page (it takes the place of ``offset``; a cursor
    this route did not issue answers ``400 invalid_cursor``). Answers ``404 better_search_disabled`` while the ``better_search`` switch is
    off and ``422 invalid_origin`` for an origin that is not a lowercase slug.
    """
    from app.switches import switch_value

    if origin is not None and not re.fullmatch(ORIGIN_PATTERN, origin):
        raise HTTPException(
            status_code=422,
            detail={"error": "invalid_origin", "message": "origin is a lowercase slug such as person or agent"},
        )
    if cursor is not None:
        try:
            offset = decode_cursor(cursor)
        except ValueError:
            raise_invalid_cursor()
        if offset > MAX_OFFSET:
            raise_invalid_cursor()
    rows, summary = svc.repo.review_view(
        human_id(user),
        opens_for_all=bool(switch_value("open_counts")),
        origin=origin,
        space=space,
        owner_inactive=owner_inactive,
        older_than_days=older_than_days,
        max_inbound=max_inbound_links,
        q=q,
        sort=sort,
        limit=limit,
        offset=offset,
        **_review_scope(user),
    )
    has_more = offset + len(rows) < summary["total"]
    return {
        "data": rows,
        "total": summary["total"],
        "limit": limit,
        "offset": offset,
        "has_more": has_more,
        "next_cursor": encode_cursor(offset + len(rows)) if has_more else None,
        "sort": sort,
        "summary": summary,
    }


def _review_error(artifact_id: str, code: str, retryable: bool) -> dict:
    return {"id": artifact_id, "result": "error", "code": code, "retryable": retryable}


def _review_moved(user: Any, artifact_id: str) -> dict:
    log_safe(user_id=human_id(user), action="artifact.trash", resource=artifact_id, params={"via": "review"})
    return {"id": artifact_id, "result": "trashed"}


def _still_manages(user: Any) -> Any:
    level_of = pub_access.locked_level_reader(user)

    def check(locked: dict, conn: Any) -> None:
        level = level_of(locked, conn)
        if level is None:
            raise TrashRefused(readable=False)
        if not pub_access.at_least(level, "manage"):
            raise TrashRefused(readable=True)

    return check


def _review_trash_step(svc: Any, user: Any, artifact_id: str, *, dry_run: bool) -> dict:
    pub = svc.repo.get(artifact_id)
    level = pub_access.effective_level(user, pub) if pub else None
    if pub is None or level is None:
        return {"id": artifact_id, "result": "not_found"}
    if pub.get("status") == "trashed":
        return {"id": artifact_id, "result": "already_trashed"}
    if not pub_access.at_least(level, "manage"):
        return {"id": artifact_id, "result": "forbidden"}
    if dry_run:
        return {"id": artifact_id, "result": "would_trash"}
    try:
        result = svc.trash_result(
            actor=_actor(user, level=level), artifact_id=artifact_id, authorize=_still_manages(user)
        )
    except TrashRefused as exc:
        return {"id": artifact_id, "result": "forbidden" if exc.readable else "not_found"}
    except ArtifactError as exc:
        return _review_error(artifact_id, exc.code, False)
    except Exception:
        log.exception("content review: trashing %s failed", artifact_id)
        return _review_error(artifact_id, "trash_failed", True)
    if not result.moved:
        return {"id": artifact_id, "result": "already_trashed"}
    if result.failure is not None:
        log.error("content review: %s was trashed but later work failed: %r", artifact_id, result.failure)
    return _review_moved(user, artifact_id)


def _review_trash_one(svc: Any, user: Any, artifact_id: str, *, dry_run: bool) -> dict:
    try:
        return _review_trash_step(svc, user, artifact_id, dry_run=dry_run)
    except Exception:
        log.exception("content review: checking %s failed", artifact_id)
        return _review_error(artifact_id, "trash_failed", True)


def _add_linked_from(svc: Any, user: Any, items: list[dict]) -> None:
    movable = [item for item in items if item["result"] == "would_trash"]
    if not movable:
        return
    try:
        linked = svc.repo.review_linked_from(human_id(user), [item["id"] for item in movable], **_review_scope(user))
    except Exception:
        log.exception("content review: reading the links to %d artifacts failed", len(movable))
        for item in movable:
            item["linked_from"] = None
            item["linked_from_error"] = True
        return
    for item in movable:
        entry = linked[item["id"]]
        item["linked_from"] = entry["items"]
        item["linked_from_truncated"] = entry["total"] > len(entry["items"])


@router.post("/review/trash", response_model=ArtifactReviewTrashResponse, response_model_exclude_unset=True)
def review_trash(
    body: ArtifactReviewTrashRequest, user: Any = Depends(get_current_user), svc: Any = Depends(_review_service)
) -> dict:
    """Move up to 100 artifacts to the trash at once, or with ``dry_run`` see what would happen.

    Authorization is per artifact, checked again right before each one moves:
    each item answers ``trashed``, ``would_trash`` (dry run, with
    ``linked_from``: up to 10 artifacts you may read that link to it, and
    ``linked_from_truncated``; when the links could not be read,
    ``linked_from`` is null and ``linked_from_error`` true), ``already_trashed`` (it is in the trash and you
    may still see it, or it was moved by someone else just before this call), ``forbidden`` (you may read it but not edit it) or
    ``not_found`` (missing or not readable by you, never told apart), or
    ``error`` with ``code`` and ``retryable`` (``trash_failed`` when the move
    failed unexpectedly; the other items still run). A retry is safe: what was
    already moved answers ``already_trashed`` to its owner and admins, and
    ``not_found`` to an Editor, who no longer sees a trashed artifact. Only an
    actual move writes ``artifact.trash`` to the audit log; the request itself
    is logged as ``artifact.review.trash`` with counts. ``ids`` holds 1-100
    unique ids (``422 duplicate_ids`` otherwise). Answers
    ``404 better_search_disabled`` while the ``better_search`` switch is off.
    """
    if len(set(body.ids)) != len(body.ids):
        raise HTTPException(
            status_code=422, detail={"error": "duplicate_ids", "message": "each artifact id may appear only once"}
        )
    items = [_review_trash_one(svc, user, artifact_id, dry_run=body.dry_run) for artifact_id in body.ids]
    if body.dry_run:
        _add_linked_from(svc, user, items)
    counts = {result: 0 for result in REVIEW_TRASH_RESULTS}
    for item in items:
        counts[item["result"]] += 1
    log_safe(
        user_id=human_id(user),
        action="artifact.review.trash",
        resource=None,
        params={"dry_run": body.dry_run, "requested": len(items), **counts},
    )
    return {"dry_run": body.dry_run, "data": items, "counts": counts}


class TagsUpdate(BaseModel):
    """``tags`` replaces the caller's set; ``add``/``remove`` apply on top."""

    tags: list[str] | None = Field(default=None, max_length=100)
    add: list[str] = Field(default_factory=list, max_length=100)
    remove: list[str] = Field(default_factory=list, max_length=100)


def _guard_widening(
    request: Request, user: Any, *, visibility: str | None, audience: str | None, current: dict
) -> bool:
    from app.auth.critical_actions import MAKE_PUBLIC, SHARE_WITH_EVERYONE, require_person_ok

    resource = f"artifact:{current.get('id') or 'new'}"
    if visibility == "public" and current.get("visibility") != "public":
        require_person_ok(request, user, what=MAKE_PUBLIC, resource=resource)
        return True
    if (
        audience == "everyone"
        and current.get("instance_audience") != "everyone"
        and current.get("visibility") != "public"
    ):
        require_person_ok(request, user, what=SHARE_WITH_EVERYONE, resource=resource)
        return True
    return False


def _require_end_step_up(request: Request, user: Any, wants_end: bool, current: dict, what: str) -> bool:
    if not wants_end:
        return False
    require_person_ok(request, user, what=what, resource=f"artifact:{current.get('id') or 'new'}")
    return True


@router.post("", status_code=201, response_model=ArtifactCreated, response_model_exclude_unset=True)
def create_artifact(
    body: ArtifactCreate, request: Request, user: Any = Depends(get_current_user), svc: Any = Depends(_service)
) -> dict:
    from app.auth.session_principal import AgentPrincipal

    # Of the restricted principals only an agent publishes: it has an
    # identity (``created_by_agent_id``) to own the result through. A
    # co-session or data-app viewer credential would publish as one of the
    # people behind it — whichever ``human_id`` happens to pick.
    if not isinstance(user, AgentPrincipal):
        pub_access.require_person(user)
    cfg = artifacts_config()
    _guard_widening(
        request,
        user,
        visibility=body.visibility or cfg["default_visibility"],
        audience=body.instance_audience,
        current={},
    )
    actor = _actor(user)
    data_reader = _data_reader(request, user)
    data_settings = body.data_settings.fields() if body.data_settings is not None else {}
    content = None
    design_system = RefChange.from_request(body.model_fields_set, "design_system", body.design_system)
    content_system = body.content_system
    try:
        if body.parts is not None:
            return _create_composed(body, actor, user, cfg, data_settings, svc, data_reader)
        if body.starter:
            from src.artifacts.report_starter import resolve_artifact_starter

            starter = resolve_artifact_starter(body.starter, actor)
            if "design_system" not in body.model_fields_set:
                design_system = RefChange.of(starter["design_system"])
            if "content_system" not in body.model_fields_set:
                content_system = starter["content_system"]
            if body.html is None and body.markdown is None:
                content = {"html": starter["skeleton_html"], "markdown_source": starter["skeleton_markdown"]}
        if content is None:
            content = body.content()
        pub = svc.create(
            actor=actor,
            title=body.title,
            content=content,
            visibility=body.visibility or cfg["default_visibility"],
            instance_audience=body.instance_audience or "shared",
            comments_open=True if body.comments_open is None else body.comments_open,
            comments_visible=True if body.comments_visible is None else body.comments_visible,
            reader_menu=cfg["reader_menu_default"] if body.reader_menu is None else body.reader_menu,
            reader_menu_hidden=body.reader_menu_hidden,
            password=body.password,
            design_system_ref=design_system,
            content_system_ref=content_system,
            writing_style_ref=body.writing_style,
            queries=body.queries,
            actions=body.actions,
            summary=body.summary,
            keywords=body.keywords,
            properties=body.properties,
            cover=body.cover,
            data_settings=data_settings,
            data_reader=data_reader,
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="artifact.create",
        resource=pub["id"],
        params={
            "visibility": pub["visibility"],
            "source_type": pub.get("source_type"),
            **data_settings,
            **_lock_params(body.queries),
        },
    )
    return {**pub, "notices": publish_notices(pub, pub), "warnings": pub.get("warnings") or []}


def _lock_params(queries: Any) -> dict[str, Any]:
    from src.artifacts.queries import lock_choices_of

    choices = lock_choices_of(queries)
    return {"certified_locks": choices} if choices else {}


def _refuse_mixed_parts(body: Any) -> None:
    sent = [
        name
        for name in ("html", "markdown", "markdown_source", "design_system", "starter")
        if name in body.model_fields_set
    ]
    if sent:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "invalid_content",
                "message": f"send parts alone, without {', '.join(sent)}",
                "hint": "a composed version names its design system in parts.design.system",
            },
        )


def _data_reader(request: Request, user: Any) -> Any:
    from app.artifacts.reader_auth import browser_reader

    return browser_reader(request, user)


def _create_composed(
    body: ArtifactCreate, actor: dict, user: Any, cfg: dict, data_settings: dict, svc: Any, data_reader: Any
) -> dict:
    from src.artifacts.composed_publish import ComposedArtifacts, require_enabled

    require_enabled()
    _refuse_mixed_parts(body)
    pub = ComposedArtifacts(svc).create(
        actor=actor,
        raw_parts=body.parts,
        title=body.title,
        visibility=body.visibility or cfg["default_visibility"],
        instance_audience=body.instance_audience or "shared",
        comments_open=True if body.comments_open is None else body.comments_open,
        comments_visible=True if body.comments_visible is None else body.comments_visible,
        reader_menu=cfg["reader_menu_default"] if body.reader_menu is None else body.reader_menu,
        reader_menu_hidden=body.reader_menu_hidden,
        password=body.password,
        content_system_ref=body.content_system,
        writing_style_ref=body.writing_style,
        queries=body.queries,
        actions=body.actions,
        summary=body.summary,
        keywords=body.keywords,
        properties=body.properties,
        cover=body.cover,
        data_settings=data_settings,
        data_reader=data_reader,
    )
    log_safe(
        user_id=human_id(user),
        action="artifact.create",
        resource=pub["id"],
        params={
            "visibility": pub["visibility"],
            "source_type": pub.get("source_type"),
            "composed": True,
            "datasets": len((pub.get("composed") or {}).get("data") or {}),
            **data_settings,
            **_lock_params(body.queries),
        },
    )
    return {**pub, "notices": publish_notices(pub, pub), "warnings": pub.get("warnings") or []}


# ---------------------------------------------------------------------------
# one artifact
# ---------------------------------------------------------------------------
@router.get("/{artifact_id}", response_model=ArtifactDetail, response_model_exclude_unset=True)
def get_artifact(
    request: Request,
    include: Literal["viewer", "settings"] | None = Query(
        default=None,
        description=(
            "viewer adds the caller's level, Ask Agnes link and last read version; settings adds that "
            "plus what an Editor's settings sheet needs."
        ),
    ),
    ctx: Any = Depends(_require_read),
    svc: Any = Depends(_service),
) -> dict:
    from app.switches import switch_value
    from src.artifacts.code_review import as_seen_at

    user, pub, level = ctx
    seen = as_seen_at(pub, level)
    out = {**svc._decorated(seen), **svc.head_summary(seen)}
    out.update(svc.cover_view({**out, "password_hash": seen.get("password_hash")}, audience=previews.MEMBER))
    if not pub_access.at_least(level, "manage"):
        _drop_manager_only(out)
    out["offline_copies"] = bool(switch_value("artifact_offline_copies"))
    _add_brain_context(out, pub, level, user)
    _add_ownership_transfer(out, pub, user)
    if include in ("viewer", "settings"):
        out["viewer"] = _viewer_context(request, user, pub, seen, level, svc)
    if include == "settings":
        from app.web.artifact_page_state import artifact_settings_context

        out["settings"] = artifact_settings_context(user, pub, level, svc)
    return out


def _owns_brain_domain_of(pub: dict, user: Any) -> bool:
    domain_id = pub.get("brain_domain_id")
    if not domain_id or not isinstance(user, dict) or not user.get("id") or user.get("principal") is not None:
        return False
    from src.corporate_memory.curation import explicit_curated_domain_ids

    return str(domain_id) in explicit_curated_domain_ids({"id": str(user["id"])})


def _add_brain_context(out: dict, pub: dict, level: str | None, user: Any) -> None:
    from app.auth.session_principal import PRINCIPAL_TYPES
    from src.artifacts import brain as brain_rules

    available = brain_rules.available()
    out["brain_available"] = available
    out["can_add_to_brain"] = (
        available and pub_access.at_least(level, "owner") and not isinstance(user, PRINCIPAL_TYPES)
    )
    out["can_remove_from_brain"] = bool(
        available
        and not isinstance(user, PRINCIPAL_TYPES)
        and pub.get("brain_state") == "added"
        and (out["can_add_to_brain"] or _owns_brain_domain_of(pub, user))
    )
    if pub.get("brain_state") == "added":
        out["brain_domain_label"] = brain_rules.domain_label(pub.get("brain_domain_id"))


def _add_ownership_transfer(out: dict, pub: dict, user: Any) -> None:
    import logging

    from src.artifacts import ownership_offers

    try:
        transfer = ownership_offers.detail_for(pub, user)
    except RequiresPostgresBackend:
        return
    except Exception:
        logging.getLogger(__name__).warning(
            "artifacts: could not read the ownership offer of %s", pub.get("id"), exc_info=True
        )
        return
    if transfer is not None:
        out["ownership_transfer"] = transfer


@router.get("/{artifact_id}/page-context", response_model=ArtifactPageContext)
def get_artifact_page_context(
    request: Request,
    page_id: str | None = Query(default=None, pattern=r"^[A-Za-z0-9_-]{1,128}$"),
    ctx: Any = Depends(_require_read),
    svc: Any = Depends(_service),
) -> dict:
    from app.artifacts.page_context import page_context

    user, pub, level = ctx
    return page_context(request, user, pub, level, svc, page_id)


@router.get("/{artifact_id}/ask-context", response_model=ArtifactAskContext)
def get_artifact_ask_context(
    artifact_id: str,
    request: Request,
    v: str | None = Query(default=None, description="A published version to ask about (default: the head)."),
    user: Any = Depends(get_current_user),
) -> dict:
    """What the Ask refusal page shows: the title and the ways back, gated as `/artifacts/{ref}/ask` is."""
    from app.web.artifact_page_state import artifact_ask_refusal, artifact_ask_target

    pub, _number = artifact_ask_target(artifact_id, user, v)
    return artifact_ask_refusal(request, user, pub)


def _ai_available() -> bool:
    from src.artifacts.summaries import model_info

    return bool(model_info()["configured"])


def viewer_last_read(svc: Any, user: Any, pub: dict) -> dict | None:
    person = pub_access.real_person(user)
    if person is None or not pub.get("readership_enabled"):
        return None
    try:
        mine = next((r for r in svc.reads.readers(pub["id"]) if r.get("user_id") == person), None)
    except RequiresPostgresBackend:
        return None
    except Exception:
        log.exception("viewer last-read lookup failed for artifact=%s", pub.get("id"))
        return None
    if not mine or not mine.get("last_read_at") or mine.get("version_number") is None:
        return None
    return {"version": int(mine["version_number"]), "at": mine["last_read_at"]}


def _viewer_context(request: Request, user: Any, pub: dict, seen: dict, level: str, svc: Any) -> dict:
    from app.api.chat import user_may_start_chat
    from app.artifacts import pages as artifact_pages
    from app.auth.elevation import admin_reach
    from app.instance_config import artifact_chat_enabled
    from app.web.artifact_page_state import artifact_sharing
    from src.repositories import users_repo
    from src.source_access.principal import is_view_as

    person = pub_access.real_person(user)
    owner = users_repo().get_by_id(pub["owner_user_id"]) or {}
    may_chat = (
        user_may_start_chat(request.app, user)
        and not is_view_as(user)
        and bool(pub.get("share_id"))
        and pub_access.at_least(level, "read")
    )
    ask_url = None
    if artifact_chat_enabled() and pub.get("chat_enabled") and may_chat and pub.get("share_id"):
        ask_url = artifact_pages.ask_page_path(str(pub["share_id"]))
    last_read = viewer_last_read(svc, user, pub)
    head = next((v for v in svc.repo.list_versions(pub["id"]) if v["number"] == seen.get("head_version")), None)
    my_tags = None
    if person is not None and pub.get("status") != "trashed":
        try:
            from src.repositories import artifact_user_tags_repo

            my_tags = artifact_user_tags_repo().tags_on(person, pub["id"])
        except RequiresPostgresBackend:
            my_tags = None
        except Exception:
            log.exception("viewer tag lookup failed for artifact=%s", pub.get("id"))
            my_tags = None
    return {
        "can_edit_summary": bool(head)
        and (
            pub_access.at_least(level, "manage")
            or (person is not None and (head or {}).get("author_user_id") == person)
        ),
        "my_tags": my_tags,
        "ai_available": _ai_available(),
        "level": level,
        "is_admin": admin_reach(user),
        "owner_name": pub_access.person_label(owner, signed_in=True, fallback=None),
        "is_brain": _is_brain_page(pub),
        "ask_url": ask_url,
        "agnes_panel": _viewer_agnes_panel(pub, level, may_chat),
        "may_start_chat": may_chat,
        "last_read": last_read,
        "edit": _viewer_edit_entry(request, user, pub, level),
        "numbers": _viewer_numbers(seen),
        **_viewer_systems(pub, head, user),
        "sharing": artifact_sharing(
            pub,
            svc.repo,
            manage=pub_access.at_least(level, "manage"),
            public_links=artifacts_config().get("external_access") != "deny",
        ),
        "status_bars": _viewer_status_bars(),
        **_viewer_page_flags(pub),
    }


def _viewer_page_flags(pub: dict) -> dict:
    from app.artifacts.page_context import page_flags

    if pub.get("status") != "trashed":
        try:
            return page_flags(pub)
        except RequiresPostgresBackend:
            pass
    return {"knowledge_spaces_enabled": False, "space_reader_enabled": False, "is_space": False, "has_pages": False}


def _is_brain_page(artifact: dict) -> bool:
    from app.auth.system_users import is_brain_artifact
    from src.brain_pages.sync import enabled

    return is_brain_artifact(artifact) and enabled()


def _viewer_status_bars() -> dict:
    config = artifacts_config()
    return {
        "draft_mode": config.get("status_bars_draft_mode", "badge"),
        "expiry_warning_days": config.get("status_bars_expiry_warning_days", 14),
        "status_enabled": lifecycle.status_enabled(),
    }


def _viewer_systems(pub: dict, head: dict | None, user: Any) -> dict:
    from app.artifacts.page_context import _head_content_system, _head_design_system

    if not head:
        return {}
    out: dict = {}
    try:
        content = _head_content_system(head.get("content_system_ref"), user)
        design = _head_design_system(head.get("design_system_ref"), head.get("design_system_ref_state"))
    except Exception:
        log.exception("viewer system lookup failed for artifact=%s", pub.get("id"))
        return {}
    if content:
        out["content_system"] = content
    if design:
        out["design_system"] = design
    return out


def _viewer_numbers(pub: dict) -> bool:
    from app.api.artifacts_reader import verifiable_numbers_capability

    try:
        return verifiable_numbers_capability(pub, signed_in=True)
    except Exception:
        log.exception("viewer numbers check failed for artifact=%s", pub.get("id"))
        return False


def _viewer_agnes_panel(pub: dict, level: str | None, may_chat: bool) -> bool:
    from app.instance_config import artifact_chat_enabled
    from src.artifacts import agnes_working_copy

    if not may_chat or pub.get("status") == "trashed" or not agnes_working_copy.enabled(pub):
        return False
    if pub_access.at_least(level, "manage"):
        return True
    return bool(artifact_chat_enabled() and pub.get("chat_enabled"))


def _viewer_edit_entry(request: Request, user: Any, pub: dict, level: str) -> dict | None:
    from dataclasses import asdict

    from app.artifacts.edit_entry import edit_entry

    try:
        entry = edit_entry(request.app, user, pub, level)
    except Exception:
        log.exception("viewer edit entry failed for artifact=%s", pub.get("id"))
        return None
    return asdict(entry) if entry else None


@router.get("/{artifact_id}/cover", response_class=Response, responses={200: {"content": {"image/*": {}}}})
def get_cover(
    ctx: Any = Depends(_require_read),
    svc: Any = Depends(_service),
    w: int | None = Query(
        default=None,
        description="480 serves a 480-wide rendition, a stored WebP delivery copy when one exists for that width "
        "(the widths in render.previews.sizes); any other value serves the 1200 one.",
    ),
) -> Response:
    """The artifact's cover image: the uploaded one, else the one extracted from the head version, else the screenshot Agnes took of it (only while its data may be shown to the caller), else a generated card.

    1200x630 (1200x900 for the screenshot), or 480 wide with ``w=480``. Cached privately for five minutes (not at all while an access end date is set, and revalidated on every use for a screenshot); the ``h`` query parameter in ``cover_url`` changes with the image.
    """
    user, pub, level = ctx
    from src.artifacts import thumbs

    stored = thumbs.stored_copy(user, pub, w, level=level) if w is not None else None
    try:
        row = svc.cover_row(pub, audience=previews.MEMBER)
        if stored is not None:
            data, content_type = stored, "image/webp"
        else:
            data, content_type = svc.cover_bytes(row, audience=previews.MEMBER)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    if stored is None and w == covers.THUMBNAIL_WIDTH:
        data = covers.thumbnail(data)
    from app.artifacts.access import access_end_rows

    if access_end_rows(str(pub["id"])):
        cache = "private, no-store"
    elif covers.cover_source_of(row) == "rendered":
        cache = "private, no-cache"
    else:
        cache = "private, max-age=300"
    return Response(
        content=data,
        media_type=content_type,
        headers={
            "cache-control": cache,
            "x-content-type-options": "nosniff",
            "content-security-policy": "default-src 'none'; sandbox",
        },
    )


@router.put("/{artifact_id}/cover", response_model=ArtifactCover)
def set_cover(body: CoverUpdate, ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)) -> dict:
    """Set the cover image (Editor). Publishes no version; the previous uploaded cover is deleted."""
    user, pub, level = ctx
    try:
        return svc.set_cover(actor=_actor(user, level=level), artifact_id=pub["id"], image_data_url=body.image)
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.delete("/{artifact_id}/cover", status_code=204)
def clear_cover(ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)) -> Response:
    """Remove the uploaded cover (Editor); the artifact falls back to its extracted or generated cover."""
    user, pub, level = ctx
    try:
        svc.clear_cover(actor=_actor(user, level=level), artifact_id=pub["id"])
    except ArtifactError as exc:
        raise _translate(exc) from exc
    return Response(status_code=204)


@router.patch("/{artifact_id}", response_model=ArtifactOut, response_model_exclude_unset=True)
def update_artifact_settings(
    body: SettingsUpdate, request: Request, ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)
) -> dict:
    user, pub, level = ctx
    approved = _guard_widening(request, user, visibility=None, audience=body.instance_audience, current=pub)
    fields = body.fields()
    cleared = approved or _require_end_step_up(request, user, "everyone_ends_at" in fields, pub, SHARE_WITH_EVERYONE)
    end_changes: list[dict] = []
    brain_results: list[Any] = []
    try:
        updated = svc.update_settings(
            actor=_actor(user, level=level),
            artifact_id=pub["id"],
            end_changes=end_changes,
            widening_cleared=cleared,
            brain_results=brain_results,
            **fields,
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    logged = {k: v for k, v in fields.items() if k != "brain_description"}
    if "brain_description" in fields:
        logged["brain_description_chars"] = len(fields["brain_description"])
    log_safe(
        user_id=human_id(user),
        action="artifact.settings.update",
        resource=pub["id"],
        params={**logged, **({"end_changes": end_changes} if end_changes else {})},
    )
    if "instance_audience" in fields:
        _reconcile_access_requests(pub["id"])
    if brain_results:
        updated = {**updated, "brain": brain_results[-1].as_dict()}
    return updated


@router.put("/{artifact_id}/brain", response_model=BrainOut)
def set_artifact_brain(body: BrainUpdate, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> dict:
    user, pub, level = ctx
    try:
        result = svc.set_brain(
            actor=_actor(user, level=level),
            artifact_id=pub["id"],
            added=body.added,
            description=body.description,
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    return result.as_dict()


def _reconcile_access_requests(artifact_id: str) -> None:
    from src.artifacts.access_requests import reconcile_open_notices

    reconcile_open_notices(artifact_id=artifact_id)


@router.put("/{artifact_id}/visibility", response_model=ArtifactOut, response_model_exclude_unset=True)
def set_visibility(
    body: VisibilityUpdate, request: Request, ctx: Any = Depends(_require_owner), svc: Any = Depends(_service)
) -> dict:
    user, pub, level = ctx
    approved = _guard_widening(request, user, visibility=body.visibility, audience=None, current=pub)
    wants_end = "ends_at" in body.model_fields_set
    cleared = approved or _require_end_step_up(request, user, wants_end, pub, MAKE_PUBLIC)
    end_changes: list[dict] = []
    try:
        updated = svc.set_visibility(
            actor=_actor(user, level=level),
            artifact_id=pub["id"],
            visibility=body.visibility,
            password=body.password,
            ends_at=body.ends_at if wants_end else UNSET,
            end_changes=end_changes,
            widening_cleared=cleared,
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="artifact.visibility.update",
        resource=pub["id"],
        params={
            "visibility": body.visibility,
            "password_set": body.password is not None,
            **({"end_changes": end_changes} if end_changes else {}),
        },
    )
    _reconcile_access_requests(pub["id"])
    return updated


@router.put("/{artifact_id}/password", response_model=ArtifactOut, response_model_exclude_unset=True)
def set_password(body: PasswordUpdate, ctx: Any = Depends(_require_owner), svc: Any = Depends(_service)) -> dict:
    user, pub, level = ctx
    try:
        updated = svc.set_password(actor=_actor(user, level=level), artifact_id=pub["id"], password=body.password)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(user_id=human_id(user), action="artifact.password.set", resource=pub["id"], params={})
    return updated


@router.delete("/{artifact_id}/password", status_code=204)
def clear_password(ctx: Any = Depends(_require_owner), svc: Any = Depends(_service)) -> None:
    user, pub, level = ctx
    try:
        svc.set_password(actor=_actor(user, level=level), artifact_id=pub["id"], password=None)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(user_id=human_id(user), action="artifact.password.clear", resource=pub["id"], params={})


@router.post("/{artifact_id}/rotate-link", response_model=ArtifactOut, response_model_exclude_unset=True)
def rotate_link(ctx: Any = Depends(_require_owner), svc: Any = Depends(_service)) -> dict:
    user, pub, level = ctx
    try:
        updated = svc.rotate_link(actor=_actor(user, level=level), artifact_id=pub["id"])
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(user_id=human_id(user), action="artifact.link.rotate", resource=pub["id"], params={})
    return updated


@router.delete("/{artifact_id}", status_code=204)
def trash_artifact(ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)) -> None:
    user, pub, level = ctx
    try:
        svc.trash(actor=_actor(user, level=level), artifact_id=pub["id"], authorize=_still_manages(user))
    except TrashRefused as exc:
        if not exc.readable:
            raise HTTPException(status_code=404, detail={"error": "artifact_not_found"}) from exc
        raise pub_access._insufficient_level(user, "manage") from exc
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(user_id=human_id(user), action="artifact.trash", resource=pub["id"], params={})


@router.post("/{artifact_id}/restore", response_model=ArtifactOut, response_model_exclude_unset=True)
def restore_artifact(ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)) -> dict:
    user, pub, level = ctx
    try:
        updated = svc.restore(actor=_actor(user, level=level), artifact_id=pub["id"])
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(user_id=human_id(user), action="artifact.restore", resource=pub["id"], params={})
    return updated


@router.delete("/{artifact_id}/purge", status_code=204)
def purge_artifact(ctx: Any = Depends(_require_owner), svc: Any = Depends(_service)) -> None:
    user, pub, level = ctx
    try:
        svc.purge(actor=_actor(user, level=level), artifact_id=pub["id"])
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(user_id=human_id(user), action="artifact.purge", resource=pub["id"], params={})


# ---------------------------------------------------------------------------
# versions
# ---------------------------------------------------------------------------
@router.post(
    "/{artifact_id}/versions",
    status_code=201,
    response_model=ArtifactVersionPublished,
    response_model_exclude_unset=True,
)
def submit_version(
    body: VersionSubmit, request: Request, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)
) -> dict:
    """Publish a new live version — Editors only; the service refuses
    anyone else with a hint to send a document comment instead."""
    user, pub, level = ctx
    try:
        if body.parts is not None:
            return _submit_composed(body, user, pub, level, svc, _data_reader(request, user))
        v = svc.submit_version(
            actor=_actor(user, level=level),
            artifact_id=pub["id"],
            content=body.content(),
            note=body.note,
            base_version=body.base_version,
            title=body.title,
            design_system_ref=RefChange.from_request(body.model_fields_set, "design_system", body.design_system),
            content_system_ref=RefChange.from_request(body.model_fields_set, "content_system", body.content_system),
            writing_style_ref=RefChange.from_request(body.model_fields_set, "writing_style", body.writing_style),
            queries=body.queries,
            actions=body.actions,
            summary=body.summary,
            keywords=body.keywords,
            properties=body.properties,
            require_head=body.require_head,
            data_reader=_data_reader(request, user),
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="artifact.version.submit",
        resource=pub["id"],
        params={"number": v["number"], "state": v["state"], **_lock_params(body.queries)},
    )
    fresh = svc.repo.get(pub["id"]) or pub
    return {
        **v,
        **svc.reader_urls(pub),
        "head_version": fresh.get("head_version"),
        "head_pinned": fresh.get("head_mode") == "pinned",
        "notices": publish_notices(v, fresh),
        "warnings": v.get("warnings") or [],
    }


def _submit_composed(body: VersionSubmit, user: Any, pub: dict, level: str, svc: Any, data_reader: Any) -> dict:
    from src.artifacts.composed_publish import ComposedArtifacts, require_enabled

    require_enabled()
    _refuse_mixed_parts(body)
    v = ComposedArtifacts(svc).update(
        actor=_actor(user, level=level),
        artifact_id=pub["id"],
        raw_parts=body.parts,
        note=body.note,
        base_version=body.base_version,
        title=body.title,
        content_system_ref=RefChange.from_request(body.model_fields_set, "content_system", body.content_system),
        writing_style_ref=RefChange.from_request(body.model_fields_set, "writing_style", body.writing_style),
        queries=body.queries,
        actions=body.actions,
        summary=body.summary,
        keywords=body.keywords,
        properties=body.properties,
        require_head=body.require_head,
        data_reader=data_reader,
    )
    log_safe(
        user_id=human_id(user),
        action="artifact.version.submit",
        resource=pub["id"],
        params={"number": v["number"], "state": v["state"], "composed": True, **_lock_params(body.queries)},
    )
    fresh = svc.repo.get(pub["id"]) or pub
    return {
        **v,
        **svc.reader_urls(pub),
        "head_version": fresh.get("head_version"),
        "head_pinned": fresh.get("head_mode") == "pinned",
        "notices": publish_notices(v, fresh),
        "warnings": v.get("warnings") or [],
    }


def _hide_properties_when_off(version: dict) -> dict:
    from app.artifacts.knowledge import enabled

    if enabled():
        return version
    return {k: v for k, v in version.items() if k != "properties"}


@router.get("/{artifact_id}/versions", response_model=ArtifactVersionsResponse, response_model_exclude_unset=True)
def list_versions(ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> dict:
    from app.artifacts.access import at_least

    user, pub, level = ctx
    from src.artifacts.code_review import reader_version_if_behind

    versions = _readable_versions(user, pub, [_hide_properties_when_off(v) for v in svc.repo.list_versions(pub["id"])])
    names = _author_names(versions)
    data = [
        {**v, "author_name": names.get(v.get("author_user_id") or f"agent:{v.get('author_agent_id')}")}
        for v in versions
    ]
    return {
        "data": data,
        "head_version": pub.get("head_version"),
        "reader_version": reader_version_if_behind(pub),
        "may_publish": at_least(level, "manage"),
    }


def _author_names(versions: list[dict]) -> dict[str, str]:
    from src.repositories import agents_repo, users_repo

    names: dict[str, str] = {}
    for v in versions:
        uid, aid = v.get("author_user_id"), v.get("author_agent_id")
        key = uid or (f"agent:{aid}" if aid else "")
        if not key or key in names:
            continue
        if uid:
            names[key] = pub_access.person_label(users_repo().get_by_id(uid), signed_in=True, fallback=uid) or uid
        else:
            found = agents_repo().get_by_id(aid) or {}
            names[key] = found.get("name") or "An agent"
    return names


@router.get("/{artifact_id}/versions/{number}", response_model=ArtifactVersion, response_model_exclude_unset=True)
def get_version(number: int, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> dict:
    from src.artifacts.errors import NotFound

    user, pub, _level = ctx
    version = svc.repo.get_version(pub["id"], number)
    if version is None or not _version_readable(user, pub, number):
        raise _translate(NotFound(f"no such version: v{number}"))
    return _hide_properties_when_off(version)


def _readable_versions(user: Any, pub: dict, versions: list[dict]) -> list[dict]:
    from app.auth.system_users import is_brain_artifact
    from src.brain_pages.access import readable_versions

    if not is_brain_artifact(pub):
        return versions
    kept = readable_versions(user, str(pub["id"]), [int(v["number"]) for v in versions])
    return [v for v in versions if int(v["number"]) in kept]


def _version_readable(user: Any, pub: dict, number: int) -> bool:
    from src.brain_pages.access import version_shown

    return version_shown(user, pub, number)


@router.get(
    "/{artifact_id}/markdown",
    response_class=Response,
    responses={200: {"content": {"text/markdown": {}}}},
)
def export_markdown(
    version: int | None = Query(default=None, ge=1, le=MAX_INT4),
    ctx: Any = Depends(_require_read),
    svc: Any = Depends(_service),
) -> Response:
    """Download one live version as Markdown from the app, without a reader-host sign-in.

    The author's own Markdown when it was kept, else a conversion; the head version when
    ``version`` is omitted. Same body, filename and hourly export counter as the reader
    host's ``/p/{share_id}/export/markdown``, charged to the caller. A version still held by the security
    check is refused to readers, as everywhere else.
    """
    from fastapi.responses import PlainTextResponse

    from src.artifacts import page_links
    from src.artifacts.code_review import as_seen_at
    from src.artifacts.errors import NotFound

    user, pub, level = ctx
    seen = as_seen_at(pub, level)
    held = seen.get("head_version") != pub.get("head_version")
    if version is None:
        version = seen.get("head_version")
    if version is None or (held and version > int(seen["head_version"])):
        raise _translate(NotFound("no such version"))
    if (svc.repo.get_version(pub["id"], version) or {}).get("state") != "live" or not _version_readable(
        user, pub, version
    ):
        raise _translate(NotFound(f"no such version: v{version}"))
    try:
        filename, content_type, body, kind = svc.export_markdown(pub["id"], version, client_key=human_id(user))
    except ArtifactError as exc:
        raise _translate(exc) from exc
    if kind == "original":
        body = page_links.rewrite_for_reader(body, seen, svc)
    response = PlainTextResponse(body, media_type=content_type)
    response.headers["content-disposition"] = f'attachment; filename="{filename}"'
    response.headers["x-artifact-markdown-source"] = kind
    return response


@router.patch(
    "/{artifact_id}/versions/{number}/summary", response_model=ArtifactVersion, response_model_exclude_unset=True
)
def set_version_summary(
    number: int, body: SummaryUpdate, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)
) -> dict:
    """Edit one version's summary and/or keywords — its author or a manager.

    Only the fields present in the body change. The text is the author's
    content and never enters the audit row: the route's declared action
    (``artifact.version.summary.update``) is all that is logged.
    """
    user, pub, level = ctx
    fields = body.model_dump(exclude_unset=True)
    try:
        return svc.set_version_summary(actor=_actor(user, level=level), artifact_id=pub["id"], number=number, **fields)
    except ArtifactError as exc:
        raise _translate(exc) from exc


def _check_suggest_rate(user_id: str, per_minute: int) -> None:
    """Per-user cap on "Generate with AI" — a fixed one-minute window on the
    coordination backend, so every process of a role-split deployment counts
    against the same bucket. A coordination outage fails OPEN: a model call
    the caller is entitled to is worth more than the cap."""
    import time

    from app.coordination.factory import coordination

    window = int(time.time() // 60)
    try:
        used = coordination().incr(f"artifact-summary-suggest:{user_id}:{window}", ttl_s=120)
    except Exception:  # noqa: BLE001 — see docstring
        return
    if used > per_minute:
        raise HTTPException(
            status_code=429,
            detail={
                "error": "rate_limited",
                "message": f"At most {per_minute} AI suggestions a minute. Try again shortly.",
            },
        )


@router.post(
    "/{artifact_id}/versions/{number}/summary/suggest",
    response_model=ArtifactSummarySuggestion,
    response_model_exclude_unset=True,
)
def suggest_version_summary(number: int, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> dict:
    """Ask the server-side model for a summary + keywords — returned, NOT saved.

    Same permission as editing the summary (the version's author or a
    manager), and independent of ``artifacts.summaries.llm_enabled`` (that
    switch governs what Agnes does unasked). The answer carries a
    ``suggestion_token``; saving the text unchanged through ``PATCH
    .../summary`` with that token stores it as ``summary_source='llm'``.

    ``409 llm_not_configured`` when the instance has no server-side model,
    ``502 llm_failed`` when the provider errors or runs past the budget
    (``artifacts.summaries.suggest_timeout_seconds``), ``429 rate_limited``
    past ``artifacts.summaries.suggest_per_minute``. A plain ``def``: the
    model call blocks, so FastAPI runs it in the thread pool.
    """
    from src.artifacts.summaries import SuggestionUnavailable, suggest_summary

    user, pub, level = ctx
    actor = _actor(user, level=level)
    config = artifacts_config()
    try:
        # Permission first — a caller who may not edit never spends a slot.
        svc.require_summary_editor(actor=actor, artifact_id=pub["id"], number=number)
        _check_suggest_rate(str(actor["id"]), config["summaries_suggest_per_minute"])
        return suggest_summary(
            svc,
            actor=actor,
            artifact_id=pub["id"],
            number=number,
            timeout_s=float(config["summaries_suggest_timeout_seconds"]),
        )
    except SuggestionUnavailable as exc:
        raise HTTPException(status_code=exc.status, detail={"error": exc.code, "message": exc.message}) from exc
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.delete("/{artifact_id}/versions/{number}", status_code=204)
def delete_version(number: int, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> None:
    user, pub, level = ctx
    try:
        svc.delete_live_version(actor=_actor(user, level=level), artifact_id=pub["id"], number=number)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(user_id=human_id(user), action="artifact.version.delete", resource=pub["id"], params={"number": number})


@router.put("/{artifact_id}/head", response_model=ArtifactOut, response_model_exclude_unset=True)
def set_head(body: HeadUpdate, ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)) -> dict:
    user, pub, level = ctx
    try:
        updated = svc.set_head(
            actor=_actor(user, level=level), artifact_id=pub["id"], mode=body.mode, number=body.number
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="artifact.head.pin",
        resource=pub["id"],
        params={"mode": body.mode, "number": body.number},
    )
    return updated


@router.get("/{artifact_id}/links", response_model=ArtifactLinksResponse, response_model_exclude_unset=True)
def get_links(ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> dict:
    """The artifact's related links, the artifacts it references and those that reference it.

    Only artifacts the caller may read appear; an unreadable one is left out
    entirely, with no title and no count.
    """
    user, pub, _level = ctx
    return links_view.public_links(links_view.visible_links(svc.repo, user, pub["id"]))


def _require_better_search(message: str = "Nearby artifacts are off on this instance") -> None:
    from app.switches import switch_value

    if not switch_value("better_search"):
        raise HTTPException(
            status_code=404,
            detail={"error": "better_search_disabled", "message": message},
        )


@router.get(
    "/{artifact_id}/nearby",
    response_model=ArtifactNearbyResponse,
    response_model_exclude_unset=True,
)
def get_nearby(
    background: BackgroundTasks,
    page_id: str | None = Query(default=None, max_length=200),
    heading: str | None = Query(default=None, max_length=2000),
    limit: int = Query(default=10, ge=1, le=25),
    ctx: Any = Depends(_require_read),
    svc: Any = Depends(_service),
) -> dict:
    """Artifacts, Pages or sections that cover a topic similar to this artifact, one of its Pages or one section.

    Computed from the stored section index, never by calling a model; a ``pending`` or
    ``model_changed`` answer queues the normal index job, which does call the embedding model. Without
    ``page_id`` or ``heading`` it compares the whole artifact (home document
    first, then its Pages); ``page_id`` compares one Page; ``heading`` (a
    heading path such as ``Plan > Risks``, ``""`` for text without a heading;
    the last part of a path such as ``Risks`` is enough when only one section
    path ends with it) compares one section, of that Page with ``page_id`` or
    of the home document without it. Only artifacts the caller may read are compared, and
    the source artifact itself is never a result. Each result names up to three
    matched section pairs with a snippet and the read tool that opens the
    place. ``index.status`` is ``ok``, ``not_configured``, ``pending``,
    ``model_changed``, ``not_indexable``, ``deadline`` or ``unavailable``; any
    status but ``ok`` comes with empty ``data`` and a one-sentence ``reason``.
    Answers ``404 better_search_disabled`` while the ``better_search`` switch is
    off, ``404 artifact_knowledge_spaces_disabled`` for ``page_id`` while Pages
    are off, ``404 page_not_found`` / ``404 section_not_found`` for an unknown
    Page or heading, ``409 ambiguous_heading`` with ``candidates`` (the full
    paths) when several section paths end with the heading, and
    ``422 invalid_page_id`` for an empty ``page_id``.
    """
    from app.artifacts.knowledge import enabled as pages_enabled
    from src.artifacts import nearby
    from src.repositories import artifact_search_sections_repo

    _require_better_search()
    user, pub, _level = ctx
    filters = _list_filters(user, view="all", tag=None, keyword=None, watching=False, made_by_agents=False)
    try:
        body = nearby.find(
            svc.repo,
            artifact_search_sections_repo(),
            uid=human_id(user),
            scope=filters,
            artifact=pub,
            page_id=page_id,
            heading=heading,
            limit=limit,
            pages_on=pages_enabled(),
        )
        if body["index"]["status"] in ("pending", "model_changed"):
            from src.artifacts import links

            background.add_task(links.enqueue_index, str(pub["id"]))
        return body
    except nearby.NearbyError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail()) from exc


@router.get("/{artifact_id}/context", response_model=ArtifactContextResponse, response_model_exclude_unset=True)
def get_context(ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> dict:
    """One-hop graph around the artifact: nodes and edges over the links the caller may read."""
    user, pub, _level = ctx
    try:
        decisions = svc.decisions.repo.list_for_graph(pub["id"], links_view.MAX_CONTEXT_DECISIONS)
    except RequiresPostgresBackend:
        decisions = []
    return links_view.context_graph(svc.repo, user, pub, decisions)


def _require_knowledge_spaces() -> None:
    from app.artifacts import knowledge

    if not knowledge.enabled():
        raise HTTPException(status_code=404, detail={"error": "artifact_knowledge_spaces_disabled"})


@router.get(
    "/{artifact_id}/knowledge",
    response_model=ArtifactKnowledgeResponse,
    response_model_exclude_unset=True,
    dependencies=[Depends(_require_knowledge_spaces)],
)
@read_once_per_request
def get_knowledge(
    max_chars: int = Query(default=30_000, ge=5_000, le=200_000),
    ctx: Any = Depends(_require_read),
    svc: Any = Depends(_service),
) -> dict:
    """Everything a reader may see about one artifact, in one read, for an agent.

    The artifact's metadata, the outline of its current version from its
    section map (each heading as plain text with the character offset
    ``GET .../content`` starts it at, plus its section ``id`` and
    ``parent_id`` when the caller may read the source), its current
    decisions, its comments (all open threads and the most recent closed ones,
    as the caller may see them), its links, its latest versions and its live
    data queries. ``max_chars`` bounds the JSON size: sections are filled in
    that order and whatever does not fit, or is capped or truncated, is listed
    in ``omitted`` with the call that reads it. Answers ``404
    artifact_knowledge_spaces_disabled`` while the ``artifact_knowledge_spaces``
    switch is off.
    """
    from app.artifacts import knowledge
    from src.artifacts.code_review import as_seen_at

    user, pub, level = ctx
    try:
        actor = _actor(user, level=level)
        return knowledge.build(
            svc,
            user,
            as_seen_at(pub, level),
            level,
            actor,
            max_chars=max_chars,
            space=knowledge.space_context(svc, user, pub, actor),
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.get(
    "/{artifact_id}/archive",
    response_class=TempFileResponse,
    status_code=200,
    responses={200: {"content": {"application/zip": {}}, "description": "The whole artifact as a ZIP archive."}},
    dependencies=[Depends(_require_knowledge_spaces)],
)
def export_artifact(
    request: Request,
    scope: Literal["history", "current"] = Query(
        default="history",
        description=(
            "`history` carries every retained revision and the trashed pages; "
            "`current` only each page's displayed revision."
        ),
    ),
    ctx: Any = Depends(_require_manage),
    svc: Any = Depends(_service),
) -> TempFileResponse:
    """Export the whole artifact as one ZIP (schema 3): a vault to read in Obsidian (a `README.md`, `Home.md`
    and one Markdown file per page) plus the byte-exact history under `.agnes/` that another instance imports.
    Scope `history` (default) carries every retained revision, every page (trashed ones too), all comments,
    replies and form responses, decisions, related links, the cover and the settings; scope `current` only the
    revision each page displays, with all comments and decisions.

    Editor (``manage``) access or admin, because the archive carries every comment and form response.
    People appear by display name only; sharing, links, passwords, webhooks, live-data identity, agent
    bindings and every user, group or agent id or email are never included. One unit of the hourly
    export counter per ZIP. The archive is built from one database snapshot, checked end to end and
    only then sent: a blob missing from the store answers ``409 export_incomplete``, never a partial
    file. Answers ``404 artifact_knowledge_spaces_disabled`` while the ``artifact_knowledge_spaces``
    switch is off.
    """
    from app.auth.public_url import public_base_url
    from app.version import APP_VERSION

    user, pub, _level = ctx
    try:
        result = svc.export_archive(
            pub["id"],
            client_key=human_id(user),
            base_url=public_base_url(request=request),
            agnes_version=APP_VERSION,
            readable=lambda other: links_view.readable(user, other),
            scope=scope,
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="artifact.exported",
        resource=pub["id"],
        params={
            "export_id": result.manifest.export_id,
            "scope": scope,
            "bytes": result.size,
            **result.manifest.counts(),
        },
    )
    return TempFileResponse(result.path, filename=result.filename, size=result.size, lock=result.lock)


@router.post(
    "/imports",
    status_code=202,
    response_model=ArtifactImportAccepted,
    responses={
        200: {"model": ArtifactImportAccepted, "description": "The same archive was already imported by this person."}
    },
    dependencies=[Depends(_require_knowledge_spaces)],
)
async def import_artifact(
    request: Request,
    as_copy: bool = Query(default=False, description="Import again even if this export was imported before."),
    user: Any = Depends(get_current_user),
    svc: Any = Depends(_service),
) -> JSONResponse:
    """Import an artifact ZIP made by `GET /api/artifacts/{id}/archive` as a new artifact owned by the caller.

    The request body is the ZIP itself (`application/zip`), streamed and capped by
    `artifacts.limits.max_transfer_bytes`. The archive is checked end to end before anything is stored; the
    import then runs in the background and the new artifact stays invisible until it completes. Answers `202`
    with the new artifact id, or `200` when this person already imported the identical file. A different file
    carrying an export id that was already imported answers `409 import_conflict` unless `as_copy=true`, which
    needs an `Idempotency-Key` header so a retried upload does not copy twice. One import per person at a
    time (`429 import_in_progress`). Poll `GET /api/artifacts/imports/{artifact_id}`. Answers
    `404 artifact_knowledge_spaces_disabled` while the `artifact_knowledge_spaces` switch is off.
    """
    from src.artifacts import transfer_import as importer
    from src.artifacts.transfer import TransferLimits

    owner = pub_access.require_person(user)
    spool = importer.UploadSpool(TransferLimits.from_config().max_transfer_bytes)
    try:
        async for chunk in request.stream():
            spool.write(chunk)
        accepted = await run_in_threadpool(
            importer.accept,
            svc=svc,
            owner_user_id=owner,
            spool=spool,
            as_copy=as_copy,
            idempotency_key=request.headers.get("Idempotency-Key"),
        )
        await run_in_threadpool(importer.finish_accept, svc, accepted, spool)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    finally:
        spool.discard()
    state = importer.public_state(accepted.row)
    return JSONResponse(
        {"artifact_id": accepted.row["id"], "import_state": state}, status_code=200 if state == "complete" else 202
    )


@router.get(
    "/imports/{artifact_id}",
    response_model=ArtifactImportStatus,
    response_model_exclude_unset=True,
    dependencies=[Depends(_require_knowledge_spaces)],
)
def get_import_status(artifact_id: str, user: Any = Depends(get_current_user), svc: Any = Depends(_service)) -> dict:
    """State, progress and report of an import the caller started.

    `import_state` is `importing`, `failed` or `complete`; `report` appears once it is complete and lists what was
    not carried over (unresolved queries, detached design or content systems, dropped references, links to the
    source instance). Only the person who started the import can read it; for anyone else this is `404`.
    """
    from src.artifacts import transfer_import as importer

    row = svc.repo.get_import_operation(artifact_id, pub_access.require_person(user))
    if row is None:
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": "no such import"})
    return importer.public_status(row)


@router.post(
    "/{artifact_id}/related",
    status_code=201,
    response_model=ArtifactRelatedCreated,
    response_model_exclude_unset=True,
)
def add_related(body: RelatedAdd, ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)) -> dict:
    """Link another artifact as related. Editor of this artifact; the caller must be able to read the target."""
    user, pub, _level = ctx
    try:
        svc._refuse_if_trashed(pub)
        return links_view.add_related(svc.repo, user, pub, body.target, human_id(user))
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.delete("/{artifact_id}/related/{target_id}", status_code=204)
def remove_related(target_id: str, ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)) -> None:
    """Remove a related link between this artifact and another."""
    _user, pub, _level = ctx
    try:
        links_view.remove_related(svc.repo, pub, target_id)
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.get("/{artifact_id}/diff/{spec}", response_model=ArtifactDiffJson, response_model_exclude_unset=True)
def diff_versions(
    spec: str,
    fmt: Literal["unified", "json", "html"] = "unified",
    ctx: Any = Depends(_require_read),
    svc: Any = Depends(_service),
):
    from fastapi.responses import PlainTextResponse, Response

    user, pub, level = ctx
    a_raw, sep, b_raw = spec.partition("..")
    if not sep or not a_raw.isdigit() or not b_raw.isdigit():
        raise HTTPException(
            status_code=400, detail={"error": "invalid_content", "message": "diff spec must be '<a>..<b>'"}
        )
    if not all(_version_readable(user, pub, int(n)) for n in (a_raw, b_raw)):
        from src.artifacts.errors import NotFound

        raise _translate(NotFound(f"no such version: v{a_raw} or v{b_raw}"))
    try:
        content_type, body = _diff(
            svc, pub["id"], int(a_raw), int(b_raw), fmt, include_query_sql=pub_access.at_least(level, "manage")
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    if content_type.startswith("application/json"):
        return Response(content=body, media_type=content_type)
    return PlainTextResponse(content=body, media_type=content_type)


def _diff(svc: Any, artifact_id: str, a: int, b: int, fmt: str, *, include_query_sql: bool) -> tuple[str, str]:
    """``svc.diff``, plus the SQL diff of ``queries.json`` for an Editor.

    ``ArtifactsService.diff`` renders the Reader-safe view — which queries
    were added, removed or changed, never their SQL — because SQL is
    Editor-only on every other surface (``GET .../data``, review #17). Only
    the json rendering carries a query section, so only an Editor asking for
    json takes the second path.
    """
    if not (include_query_sql and fmt == "json"):
        return svc.diff(artifact_id, a, b, fmt)
    from src.artifacts.diff import DiffError, compute_diff
    from src.artifacts.errors import TooLarge

    try:
        return compute_diff(
            svc._version_text(artifact_id, a),
            svc._version_text(artifact_id, b),
            fmt,
            svc.limits["diff_max_bytes"],
            include_query_sql=True,
        )
    except DiffError as exc:
        raise TooLarge(str(exc), hint="diff the Markdown sources, or raise artifacts.limits.diff_max_bytes") from exc


class EmbedCodesBody(BaseModel):
    versions: list[int] = Field(min_length=1, max_length=2)
    #: What the frame the code opens is for. ``embed`` is the compare modal's
    #: read-only preview; ``ask`` is the companion page's frame, which the
    #: reader host renders like the reading page (live-data token, selection
    #: helper) when — and only when — the URL also says ``ask=1``.
    purpose: Literal["embed", "ask", "view"] = "embed"
    page_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,128}$")


def _ask_embed_allowed(artifact: dict, user: Any) -> bool:
    """May ``user`` mint an ``ask`` code for ``artifact``?

    The ONE place the ask-mode gate lives: the instance switch
    ``artifacts.chat.enabled`` (read per call, never cached). NOT the
    artifact's own ``chat_enabled`` opt-in: an ask frame is a live view of
    an artifact the caller can already read — its data and its text are
    theirs through the API anyway — so a conversation may dock ANY readable
    artifact beside it (#2983, PM decision 2). The per-artifact toggle keeps
    governing the Ask Agnes entry point, the pinned agent and the suggested
    questions, which the conversation's own binding checks. Who may ask at
    all is settled before this is called — the caller has passed
    ``_embed_read_ctx`` and the restricted-principal refusal — so ``user``
    and ``artifact`` are not consulted here; they stay in the signature for
    the rule that will narrow it.
    """
    from app.instance_config import artifact_chat_enabled

    del user, artifact
    return artifact_chat_enabled()


def _embed_read_ctx(request: Request, user: Any, ref: str, purpose: str) -> tuple[Any, dict, str]:
    """``(user, artifact, level)`` for a mint — the SAME rule the frame's
    page applies, which depends on the purpose.

    ``embed`` (the compare modal) keeps ``_require_read``: the internal id
    and a level of the caller's own. ``ask`` is minted by the companion page,
    which admits — like "Discuss in Agnes" and the companion binding — a
    signed-in reader who reaches a public artifact by its CURRENT share id
    with no grant (``resolve_agent_artifact`` + ``agent_read_level``); gating
    the mint on the narrower rule rendered that reader the page and then
    answered its mint 404, so the frame never opened. The page sends the
    ref it was opened with, so a rotated link cuts the mint off with the
    page. Unreadable is the same 404 either way.
    """
    if purpose != "ask":
        return _require_read(request, artifact_id=ref, user=user)
    pub = pub_access.resolve_agent_artifact(ref)
    level = pub_access.agent_read_level(user, pub, ref) if pub else None
    if pub is None or level is None or not pub_access.at_least(level, "read"):
        raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
    return user, pub, level


def _require_live_page_versions(pub: dict, page_id: str, numbers: list[int]) -> None:
    from app.artifacts.reader_auth import space_reader_enabled
    from src.artifacts.pages import home_page_id
    from src.repositories import artifact_pages_repo

    not_found = HTTPException(status_code=404, detail={"error": "page_not_found"})
    if not space_reader_enabled() or page_id == home_page_id(str(pub["id"])):
        raise not_found
    pages = artifact_pages_repo()
    page = pages.get(str(pub["id"]), page_id)
    if page is None or page.get("trashed_at") is not None or page.get("head_version") is None:
        raise not_found
    for number in numbers:
        row = pages.version(page_id, number)
        if row is None or row.get("state") != "live":
            raise HTTPException(status_code=404, detail={"error": "version_not_found", "number": number})


@router.post("/{artifact_id}/embed-codes", response_model=ArtifactEmbedCodesResponse, response_model_exclude_unset=True)
def mint_embed_codes(artifact_id: str, request: Request, body: EmbedCodesBody, user: Any = Depends(get_current_user)):
    """One-time codes that let this origin frame ``/v/{n}/embed``.

    The compare modal and the companion page live on this origin and frame
    the READER host. A browser does not send the reader host's
    ``pub_session`` cookie into a frame whose top-level page is another
    site, so without this an instance-only artifact could only ever show the
    embed gate there. Each code is:

    * single-use (the reader host redeems it with a get-and-delete),
    * alive for ``EMBED_CODE_TTL_SECONDS`` (120 s),
    * bound to this artifact, ONE version, the caller, the reader host and
      its ``purpose``, and read-only (no menu, no write route; a data token
      only in ask mode, and a read-only one);
    * stored hashed (``embed_code_key``) and never logged.

    ``purpose`` is ``embed`` (the compare modal's read-only preview, the
    default) or ``ask``: the companion page's frame, which the reader host
    renders with the reading page's live-data tail and the selection helper
    — see ``version_embed``. An ``ask`` code names exactly one version and
    passes ``_ask_embed_allowed`` — the instance switch, not the artifact's
    own chat opt-in (``409 artifact_chat_disabled`` otherwise).

    The reader host re-checks the caller's CURRENT access and that the
    artifact is not trashed when the code is spent, so a code outlives
    neither a revoked grant nor the bin. Each code is also bound to the
    credential that minted it, its issue time and the view-as mode
    (``origin_binding``): a logout, a deactivation or a view-as change before
    it is spent leaves it opening nothing. Only a live version is codeable;
    anything else answers ``404 version_not_found``, like an unknown number.
    A UI helper only: an agent or a script reads a version through
    ``/versions/{n}`` or the reader host with its own credentials.

    ``artifact_id`` is the internal id for ``embed``; for ``ask`` it may also
    be the current share id (``_embed_read_ctx``).

    ``page_id`` mints for one Page instead (the viewer's compare on a Page,
    or its canvas reading a Page): each number must be a live version of
    that live Page, the code is bound to the Page as well, and ``purpose``
    is ``embed`` or ``view`` (a ``view`` code needs the same switch as a
    home one; ``ask`` is ``422 page_embed_plain_only``). The home Page is the artifact itself, so
    it is minted without ``page_id``; an unknown, moved or trashed Page, or
    Pages switched off, is ``404 page_not_found``.

    A ``view`` code also comes with a frame ticket per version (``frames``):
    signed, bound to the caller, the version and the same credential binding
    as the code, it lets ``GET /api/artifacts/{id}/data-status`` tell whether
    the frame opened with that code still has live data.
    """
    from fastapi.responses import JSONResponse

    minted = authorize_and_mint_embed_codes(
        request, user, artifact_id, lambda _pub, _level: body.versions, purpose=body.purpose, page_id=body.page_id
    )
    out: dict[str, Any] = {"codes": minted.codes, "expires_in": minted.expires_in}
    if minted.frames:
        out["frames"] = minted.frames
    return JSONResponse(out, headers={"cache-control": "no-store"})


@dataclass(frozen=True)
class MintedEmbedCodes:
    artifact: dict
    codes: dict[str, str]
    frames: dict[str, str]
    expires_in: int


def authorize_and_mint_embed_codes(
    request: Request,
    user: Any,
    artifact_id: str,
    versions: Callable[[dict, str], Iterable[int]],
    *,
    purpose: Literal["embed", "ask", "view"],
    page_id: str | None = None,
) -> MintedEmbedCodes:
    import json as _json

    from app import instance_config
    from app.artifacts.reader_auth import EMBED_CODE_TTL_SECONDS, origin_binding
    from app.auth.session_principal import PRINCIPAL_TYPES
    from app.coordination.factory import coordination
    from src.artifacts.reader_data_status import frame_ticket_claims
    from src.artifacts.secrets import embed_code_key, mint_frame_ticket, new_handoff_code
    from src.repositories import artifacts_repo

    user, pub, level = _embed_read_ctx(request, user, artifact_id, purpose)
    config = instance_config.artifacts_config()
    host = (config.get("host") or "").strip().lower().rstrip(".")
    if not config.get("enabled") or not host:
        raise HTTPException(status_code=404, detail={"error": "artifacts_disabled"})
    if pub.get("status") == "trashed":
        raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
    # A restricted principal (agent, data-app viewer, shared session) would
    # be redeemed as its HUMAN on the reader host — wider than its own scope.
    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(status_code=403, detail={"error": "embed_codes_interactive_only"})

    uid = human_id(user)
    binding = origin_binding(request, uid)
    if binding is None:
        raise HTTPException(status_code=403, detail={"error": "embed_codes_interactive_only"})
    repo = artifacts_repo()
    numbers = list(dict.fromkeys(int(n) for n in versions(pub, level)))
    if page_id is not None and purpose == "ask":
        raise HTTPException(status_code=422, detail={"error": "page_embed_plain_only"})
    if purpose == "ask":
        if len(numbers) != 1:
            raise HTTPException(status_code=422, detail={"error": "ask_embed_one_version"})
        if not _ask_embed_allowed(pub, user):
            raise HTTPException(status_code=409, detail={"error": "artifact_chat_disabled"})
    if purpose == "view":
        from app.switches import switch_value

        if not switch_value("artifact_viewer"):
            raise HTTPException(status_code=409, detail={"error": "artifact_viewer_disabled"})
    for number in numbers:
        if not _version_readable(user, pub, number):
            raise HTTPException(status_code=404, detail={"error": "version_not_found", "number": number})
    if page_id is not None:
        _require_live_page_versions(pub, page_id, numbers)
    else:
        for number in numbers:
            version = repo.get_version(pub["id"], number)
            if version is None or version["state"] != "live":
                raise HTTPException(status_code=404, detail={"error": "version_not_found", "number": number})

    codes: dict[str, str] = {}
    frames: dict[str, str] = {}
    backend = coordination()
    for number in numbers:
        code = new_handoff_code()
        payload = {
            "artifact_id": str(pub["id"]),
            "share_id": str(pub["share_id"]),
            "number": number,
            "user_id": uid,
            "host": host,
            "read_only": True,
            "binding": binding,
            "purpose": purpose,
        }
        if page_id is not None:
            payload["page_id"] = page_id
        backend.kv_set(embed_code_key(code), _json.dumps(payload), ttl_s=EMBED_CODE_TTL_SECONDS)
        codes[str(number)] = code
        if purpose == "view":
            frames[str(number)] = mint_frame_ticket(
                frame_ticket_claims(pub, user_id=uid, number=number, page_id=page_id, binding=binding)
            )
    return MintedEmbedCodes(artifact=pub, codes=codes, frames=frames, expires_in=EMBED_CODE_TTL_SECONDS)


# ---------------------------------------------------------------------------
# personal tags
# ---------------------------------------------------------------------------


@router.put("/{artifact_id}/tags", response_model=ArtifactTagsUpdateResponse, response_model_exclude_unset=True)
def set_my_tags(body: TagsUpdate, ctx: Any = Depends(_require_read)) -> dict:
    """Set the caller's private tags on one artifact they can read.

    ``_require_read`` is the access check: an artifact the caller cannot
    read is the usual ``404 artifact_not_found``, so a tag can never be
    used to probe for one. Tag values are the caller's own content and never
    enter the audit row — the route's declared action is all that is logged.
    """
    from src.repositories import artifact_user_tags_repo
    from src.repositories.artifact_user_tags_pg import InvalidTag

    user, pub, _level = ctx
    uid = pub_access.require_person(user)
    try:
        tags = artifact_user_tags_repo().update_tags(
            uid, pub["id"], replace=body.tags, add=body.add, remove=body.remove
        )
    except InvalidTag as exc:
        raise HTTPException(status_code=400, detail={"error": "invalid_tag", "message": str(exc)}) from exc
    return {"artifact_id": pub["id"], "tags": tags}


# ---------------------------------------------------------------------------
# readership (wave 2 Task 5, spec §3)
# ---------------------------------------------------------------------------


@router.get("/{artifact_id}/reads", response_model=ArtifactReadsResponse, response_model_exclude_unset=True)
def get_reads(ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)) -> dict:
    """Manage-only: recent reads plus the summary counts (spec §3).

    Not audited beyond the route's own read posture — this exposes nothing
    an owner/manager couldn't already infer from the artifact itself.
    """
    _user, pub, _level = ctx
    try:
        return svc.reads_summary(pub["id"])
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.get("/{artifact_id}/visits", response_model=ArtifactVisitsResponse, response_model_exclude_unset=True)
def get_visits(
    include_uninteracted: bool = Query(False),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=MAX_OFFSET),
    ctx: Any = Depends(_require_manage),
    svc: Any = Depends(_service),
) -> dict:
    """Manage-only: measured visits, newest first.

    Visits with no trusted input (a link scanner, an unattended tab) are left
    out unless ``include_uninteracted`` is true; ``total`` counts the same set.
    """
    _user, pub, _level = ctx
    try:
        return svc.list_visits(pub["id"], include_uninteracted=include_uninteracted, limit=limit, offset=offset)
    except ArtifactError as exc:
        raise _translate(exc) from exc


# ---------------------------------------------------------------------------
# change webhooks (wave 2 Task 5, spec §3)
# ---------------------------------------------------------------------------


@router.get("/{artifact_id}/webhooks", response_model=ArtifactWebhooksResponse, response_model_exclude_unset=True)
def list_webhooks(ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)) -> dict:
    _user, pub, _level = ctx
    try:
        # Serialized again at the edge: the signing key must not ride out even
        # if a service implementation hands a raw row up.
        return {"data": [public_webhook(w) for w in svc.list_webhooks(pub["id"])]}
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.post(
    "/{artifact_id}/webhooks", status_code=201, response_model=ArtifactWebhook, response_model_exclude_unset=True
)
def create_webhook(body: WebhookCreate, ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)) -> dict:
    user, pub, level = ctx
    try:
        webhook = svc.create_webhook(
            actor=_actor(user, level=level),
            artifact_id=pub["id"],
            url=body.url,
            events=body.events,
            auth_header=body.auth_header.model_dump() if body.auth_header is not None else None,
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="artifact.webhook.create",
        resource=pub["id"],
        params={
            "webhook_id": webhook["id"],
            "events": webhook.get("events"),
            "auth_header_name": webhook.get("auth_header_name"),
        },
    )
    return public_webhook(webhook)


@router.delete("/{artifact_id}/webhooks/{webhook_id}", status_code=204)
def delete_webhook(webhook_id: str, ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)) -> None:
    user, pub, _level = ctx
    try:
        svc.delete_webhook(artifact_id=pub["id"], webhook_id=webhook_id)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="artifact.webhook.delete",
        resource=pub["id"],
        params={"webhook_id": webhook_id},
    )


@router.post(
    "/{artifact_id}/webhooks/{webhook_id}/test", response_model=DeliveryTestResult, response_model_exclude_unset=True
)
def send_webhook_test(webhook_id: str, ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)) -> dict:
    """Send one ``kinds: ["test"]`` delivery now; answer how the receiver took it.

    ``200`` whether or not the receiver accepted it — ``{status_code, ok,
    error, duration_ms}`` is the result being asked for, and a refused or
    unreachable receiver is part of that answer rather than an API error.
    Runs in the threadpool: the delivery is a blocking HTTP call bounded by
    the delivery timeout.
    """
    user, pub, _level = ctx
    try:
        result = svc.send_test_webhook(artifact_id=pub["id"], webhook_id=webhook_id)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="artifact.webhook.test",
        resource=pub["id"],
        params={"webhook_id": webhook_id, "ok": result["ok"], "status_code": result["status_code"]},
    )
    return result


# ---------------------------------------------------------------------------
# live data (wave 2, Task 4, spec §2.1/§2.3/§6)
# ---------------------------------------------------------------------------
@router.get("/{artifact_id}/data-settings", response_model=ArtifactDataSettings, response_model_exclude_unset=True)
def get_data_settings(ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)) -> dict:
    _user, pub, _level = ctx
    return svc.data_settings(pub["id"])


@router.put(
    "/{artifact_id}/data-settings",
    response_model=ArtifactDataSettings,
    response_model_exclude_unset=True,
    responses={
        400: {
            "model": ArtifactErrorResponse,
            "description": (
                "`invalid_content`: a setting is out of range, for example `refresh_min_interval_s` below the "
                "instance floor `artifacts.limits.min_refresh_interval_s`."
            ),
        },
        409: {
            "model": ArtifactErrorResponse,
            "description": (
                "The data mode is refused (`audience_exceeded`, `identity_cannot_read`, `input_needs_viewer_mode`), or "
                "`certified_locks` is: `certified_query_not_certified` (the query has no current certification), "
                "`parameters_incompatible` or `inputs_invalid` (its current version does not fit the entry), "
                "`too_many_certified_locks`."
            ),
        },
    },
)
def set_data_settings(
    body: DataSettingsUpdate, ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)
) -> dict:
    user, pub, level = ctx
    fields = body.fields()
    try:
        updated = svc.set_data_settings(actor=_actor(user, level=level), artifact_id=pub["id"], **fields)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(user_id=human_id(user), action="artifact.data_settings.update", resource=pub["id"], params=fields)
    return updated


@router.get("/{artifact_id}/data", response_model=ArtifactDataResponse, response_model_exclude_unset=True)
@read_once_per_request
def get_data(
    request: Request = None,  # type: ignore[assignment]
    ctx: Any = Depends(_require_read),
    svc: Any = Depends(_service),
    rows: bool = Query(
        default=True,
        description="false: each snapshot without its rows (refresh time, row count, verification only).",
    ),
) -> dict:
    """Manifest + current snapshots for scripts (CLI/MCP), main-origin —
    the reader-host counterpart lives under ``/_pub/p/{share_id}/data``.
    ``viewer`` mode has nothing to show here: a viewer-mode snapshot belongs
    to one reader's own refresh, which this route — caller-agnostic by
    ``require_artifact_level`` — has no single viewer identity for. Where
    each read computes the caller's own numbers (``computed_on_read`` true),
    the answer only describes the queries: no refresh is offered and no
    personal result state is read; read numbers with ``GET .../data/{name}``.

    A ``shared`` artifact answers only while its backing account's audience
    covers the artifact's current audience — the same rule the reader host's
    data token enforces (``409 audience_exceeded`` otherwise; with
    ``artifact_data_approvals`` on, ``reason`` says ``reader`` or
    ``artifact``)."""
    from app.artifacts.reader_auth import browser_reader
    from app.artifacts.access import at_least
    from src.artifacts.audience import require_audience
    from src.artifacts.certified_entries import version_locks
    from src.artifacts.code_review import as_seen_at
    from src.artifacts.ledger_access import attribute
    from src.artifacts.live_data import live_data_service

    user, pub, level = ctx
    pub = as_seen_at(pub, level)
    disclosed_to = browser_reader(request, user)
    try:
        require_audience(pub, reader=disclosed_to)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    live = attribute(live_data_service(), "agent_access")
    from src.artifacts.agent_access import computes_on_read
    from src.artifacts.mcp_fetch_admission import enabled as fetches_enabled

    on_read = computes_on_read(live, pub)
    parsed = live.manifest(pub) if pub.get("data_mode") == "viewer" and fetches_enabled() else None
    has_fetches = bool(getattr(parsed, "fetches", None))
    manifest = live.manifest_for(pub)
    runs_as_reader = has_fetches or any(entry.get("own_sign_in") for entry in manifest["queries"])
    reader = user if runs_as_reader and pub.get("data_mode") == "viewer" and _plain_person(user) else None
    if reader is not None and not on_read and _may_see_own_viewer_data(live, pub, reader, request):
        manifest = live.manifest_for(pub, viewer=reader)
    if on_read:
        manifest.update(can_refresh=False, next_allowed_at=None, computed_on_read=True)
        for entry in manifest["queries"]:
            for field in _KEPT_RESULT_FIELDS:
                entry.pop(field, None)
    for entry in manifest["queries"]:
        entry.pop("own_sign_in", None)
    if has_fetches:
        from src.artifacts.fetch_live import manifest_fetches

        manifest["fetches"] = manifest_fetches(parsed)
    # Editors see each query's SQL (the detail page's Data table expands a
    # row to it); a reader gets names and freshness only, as on the reader host.
    if at_least(level, "manage") and pub.get("data_mode") in ("shared", "viewer"):
        sql_by_name = {q.name: q.sql or None for q in live.manifest(pub).queries}
        for entry in manifest["queries"]:
            entry["sql"] = sql_by_name.get(entry["name"])
        locks = version_locks(live.manifest(pub))
        for entry in manifest["queries"]:
            entry.update(locks.get(entry["name"], {}))
    snapshots = {
        entry["name"]: live.snapshot(pub, entry["name"], include_rows=rows)
        for entry in manifest["queries"]
        if pub.get("data_mode") == "shared"
    }
    from src.artifacts.data_approvals import open_manifest, result_closed

    manifest = open_manifest(pub, disclosed_to, manifest)
    for name, snapshot in snapshots.items():
        if snapshot is not None and result_closed(pub, disclosed_to, name, snapshot.get("generation")):
            snapshots[name] = snapshot = None
        if snapshot is not None:
            snapshot["verification_detail"] = live.verification_detail(
                pub,
                name,
                user if isinstance(user, dict) else None,
                (snapshot.get("verification") or {}).get("result_id"),
            )
    return {**manifest, "snapshots": snapshots}


_KEPT_RESULT_FIELDS = (
    "refreshed_at",
    "stale_seconds",
    "row_count",
    "truncated",
    "last_error",
    "last_attempt_at",
    "result_duration_ms",
    "last_attempt_duration_ms",
    "last_attempt_status",
    "auto_refresh_due",
    "withheld",
    "result_generation",
)


def _may_see_own_viewer_data(live: Any, pub: dict, reader: dict, request: Request | None) -> bool:
    from src.artifacts.code_review import viewer_hold
    from src.source_access.refusals import SourceAccessRefusal

    try:
        if viewer_hold(pub, pub.get("head_version"), schedule=False) is not None:
            return False
        live.require_person_session(pub, reader, request)
    except (ArtifactError, SourceAccessRefusal):
        return False
    return True


def _plain_person(user: Any) -> bool:
    from app.auth.session_principal import PRINCIPAL_TYPES

    from src.source_access.principal import is_view_as

    if not isinstance(user, dict) or isinstance(user, PRINCIPAL_TYPES) or not user.get("id"):
        return False
    return not is_view_as(user)


@router.post(
    "/{artifact_id}/data/refresh",
    status_code=202,
    response_model=ArtifactRefreshQueued,
    response_model_exclude_unset=True,
)
def refresh_data(request: Request, ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)) -> dict:
    """Enqueue a ``shared`` refresh under the backing account.

    Same gate as the reader host's refresh: the audience rule (``409
    audience_exceeded``), a ``shared`` data mode (``409 data_disabled`` /
    ``data_mode_mismatch``) and the author-set cadence — inside it the answer
    is ``429 refresh_too_soon`` with ``next_allowed_at``, since a script has
    no last-result panel to render instead."""
    from app.artifacts.reader_auth import browser_reader
    from src.artifacts.audience import require_audience
    from src.artifacts.live_data import live_data_service, shared_refresh_pending

    user, pub, _level = ctx
    live = live_data_service()
    try:
        require_audience(pub, reader=browser_reader(request, user))
        pending = shared_refresh_pending(live, pub)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    if pending is not None:
        raise HTTPException(
            status_code=429,
            detail={
                "error": "refresh_too_soon",
                "message": f"the next refresh is allowed at {pending}",
                "hint": "read the current snapshot with GET /api/artifacts/<id>/data",
                "next_allowed_at": pending,
            },
        )
    try:
        from src.artifacts.usage_telemetry import is_human

        job_id = live.enqueue_refresh(pub["id"], human_id(user), by_principal=not is_human(user))
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="artifact.data.refresh",
        resource=pub["id"],
        params={"job_id": job_id},
    )
    return {"job_id": job_id}


# ---------------------------------------------------------------------------
# Ask Agnes in Artifacts, phase 1 (spec:
# docs/superpowers/specs/2026-09-27-ask-agnes-in-artifacts-design.md) —
# main-origin, caller-authorised reads of an artifact's
# content and its live-data queries. Both are thin adapters over
# ``src/artifacts/agent_access.py``, which owns the whole gate (level, held
# viewer data, audience); a route here never re-derives any of it.
# ---------------------------------------------------------------------------
@router.get("/{artifact_id}/content", response_model=ArtifactContentResponse, response_model_exclude_unset=True)
def get_content(
    version: int | None = Query(default=None, ge=1),
    representation: Literal["agent", "source", "html"] = Query(default="agent"),
    offset: int = Query(default=0, ge=0, le=MAX_OFFSET),
    limit: int = Query(default=40000, ge=1, le=200_000),
    ctx: Any = Depends(_require_agent_read),
    svc: Any = Depends(_service),
) -> dict:
    """One version's text, paged — the read surface an agent (MCP tool /
    CLI, later tasks) answers a question about the document from.

    ``representation="agent"`` (default) is the author's own Markdown when
    there is one, else a Markdown/plain-text conversion — never raw markup
    to execute. ``"source"`` is the retained source verbatim and needs at
    least Editor (``manage``) access, same as the export/source routes.
    ``"html"`` is the stored page of a version published as HTML, needs the
    same access and the Space reader switches; ``html_available`` says when
    that page exists but another representation was returned.
    Charges the per-artifact-per-client hourly export counter under the
    caller's id — one unit per version and representation per hour,
    whatever the ``offset`` — and only once the version is known to exist.

    ``{artifact_id}`` is the internal id or the share id. Besides a grant, a
    signed-in person may read a ``public`` link they hold no grant for,
    exactly as the reader host does — but only when addressing it by its
    CURRENT share id, so "Rotate link" cuts them off here too
    (``agent_read_level``).
    """
    from src.artifacts.agent_access import read_content
    from src.brain_pages.access import require_version_shown

    user, pub, level = ctx
    try:
        require_version_shown(user, pub, version)
        return read_content(
            svc,
            pub,
            level,
            version=version,
            representation=representation,
            offset=offset,
            limit=limit,
            client_key=human_id(user),
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc


def _require_reader_data_parity(user: Any, pub: dict) -> None:
    """A caller admitted ONLY through the public-link allowance
    (``agent_read_level`` — no grant, no ownership) gets live data exactly
    when the reader host would give that same signed-in person a data token
    that ``verify_data_token`` honours: its own predicates, called here
    rather than re-implemented — ``reader_level`` (else the same 404) and the
    backing account's audience (``require_audience``, 403 as there).
    ``public_snapshot_allowed`` is the ANONYMOUS reader's gate and does not
    apply to a signed-in one on either host. A caller with a grant keeps the
    ordinary rules ``read_query`` applies."""
    from app.artifacts import access, reader_auth
    from src.artifacts import audience

    if access.effective_level(user, pub) is not None:
        return
    if not access.at_least(reader_auth.reader_level(user, pub), "read"):
        raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
    audience.require_audience(pub, reader=user, status_code=403)


_WATCHERS: set[asyncio.Task] = set()


async def _watch_disconnect(request: Request, cancel: threading.Event, finished: threading.Event) -> None:
    while not (cancel.is_set() or finished.is_set()):
        message = await request.receive()
        if message.get("type") == "http.disconnect":
            if not finished.is_set():
                cancel.set()
            return


async def _until_disconnected(request: Request, cancel: threading.Event, work: Callable[[], Any]) -> Any:
    finished = threading.Event()
    watcher = asyncio.create_task(_watch_disconnect(request, cancel, finished))
    _WATCHERS.add(watcher)
    watcher.add_done_callback(_WATCHERS.discard)
    try:
        return await run_in_threadpool(work)
    except BaseException:
        cancel.set()
        raise
    finally:
        finished.set()
        watcher.cancel()


def _model_response(model: type[BaseModel], content: dict, status_code: int = 200) -> Response:
    from app.serialization import AgnesJSONResponse

    shaped = model.model_validate(content).model_dump(mode="json", by_alias=True, exclude_unset=True)
    return AgnesJSONResponse(shaped, status_code=status_code)


@router.get("/{artifact_id}/data/{name}", response_model=ArtifactQueryResult, response_model_exclude_unset=True)
async def get_data_query(
    name: str,
    request: Request,
    compute: bool = Query(
        True,
        description="False answers only from a result already stored for the caller and never runs the query: a "
        "viewer-mode query with none answers `404 no_snapshot`, except one that needs a connection the caller "
        "has not made, which answers as a normal read does (200 with the connection error and no rows).",
    ),
    ctx: Any = Depends(_require_agent_read),
) -> Response:
    """One published query's current result, as the CALLER would see it.

    Declared after ``/data``/``/data/refresh`` so a literal path segment is
    never mistaken for a query ``name``. Mirrors the reader host's
    ``/data/{name}`` gate: a ``shared`` artifact answers only while its
    backing account's audience still covers the current sharing (``409
    audience_exceeded``); a held security check of a ``viewer``-mode version
    refuses with ``409`` (``src/artifacts/code_review.py::hold_error``)
    before anything runs. Where the instance computes per-reader numbers on
    read (``artifact_live_direct``), every ``viewer``-mode read computes the
    query fresh for the caller and keeps nothing: it costs one open of the
    caller's daily allowance for the report (``429
    direct_open_quota_exhausted`` once spent, ``429 direct_open_busy`` while
    too many of the caller's opens run, ``503 query_slots_busy`` when no query
    slot frees in time), a repeated or retried read computes and costs again,
    and a read the caller abandons stops (``409 compute_cancelled``).
    ``refreshed_at`` is when it was computed; ``stale_seconds`` and ``due``
    are absent. Otherwise a ``viewer``-mode query answers as the caller's own
    kept result, and a caller's FIRST read computes it on the spot, subject
    to the same refresh cooldown and daily refresh cap a manual refresh is
    (``409`` once the daily cap is exhausted). ``compute=false`` never
    computes: it reads only a stored result, runs nothing and requests no
    security review (a query needing a connection the caller lacks still
    answers with that error, as by default). ``artifact.data_mode ==
    "none"`` is ``409 data_disabled``; an unknown query ``name`` is ``404
    no_such_query``; a known query with genuinely no result is ``404
    no_snapshot``. A query over its row cap is ``422 row_cap_exceeded``. The
    result's ``error`` field carries a failed or entitlement-denied query's
    message — such a query still answers ``200`` with its rows emptied out,
    which without ``error`` would read indistinguishably from "the query ran
    and found nothing"."""
    cancel = threading.Event()
    return await _until_disconnected(
        request, cancel, partial(_data_query_response, name, request, ctx, cancel, compute)
    )


def _data_query_response(name: str, request: Request, ctx: Any, cancel: threading.Event, compute: bool) -> Response:
    return _model_response(ArtifactQueryResult, _data_query_answer(name, request, ctx, cancel, compute))


@read_once_per_request
def _data_query_answer(name: str, request: Request, ctx: Any, cancel: threading.Event, compute: bool = True) -> dict:
    from app.artifacts.reader_auth import browser_reader
    from src.artifacts.agent_access import FRESH_WHEN_ENABLED, LEGACY_SNAPSHOT, read_query
    from src.artifacts.compute import HttpOrigin

    user, pub, level = ctx
    try:
        _require_reader_data_parity(user, pub)
        return read_query(
            pub,
            name,
            level=level,
            viewer=user,
            policy=FRESH_WHEN_ENABLED if compute else LEGACY_SNAPSHOT,
            origin=HttpOrigin(request),
            http_request=request,
            compute=compute,
            schedule_review=compute,
            reader=browser_reader(request, user),
            cancel=cancel,
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc


def _run_surface(pub: dict, ref: str, name: str, run_key: str, payload: dict) -> dict:
    from src.artifacts.agent_access import artifact_identity

    return {
        **payload,
        **artifact_identity(pub),
        "result_url": f"/api/artifacts/{ref}/data/{name}/runs/{run_key}",
    }


def _hold_filtered_viewer_data(pub: dict) -> None:
    if (pub.get("data_mode") or "none") != "viewer":
        return
    from src.artifacts.code_review import hold_error, viewer_hold

    hold = viewer_hold(pub, pub.get("head_version"))
    if hold is not None:
        raise hold_error(hold)


@router.post(
    "/{artifact_id}/data/{name}/runs",
    response_model=ArtifactFilteredRun,
    response_model_exclude_unset=True,
    responses={202: {"model": ArtifactFilteredRun, "description": "The run was queued or is already in flight."}},
)
async def create_filtered_run(
    artifact_id: str,
    name: str,
    body: ArtifactFilteredRunRequest,
    request: Request,
    response: Response,
    ctx: Any = Depends(_require_agent_read),
) -> Response:
    """Run a verified-metric entry with the caller's own filters, or a sql entry with the caller's own parameters.

    `200` with the result when an identical run is cached; `202` with the
    `run_key` and `result_url` to poll when it was queued (`shared` mode) or is
    already in flight; `viewer` mode runs inline as the caller. Where the
    instance computes per-reader numbers on read (`artifact_live_direct`), a
    `viewer`-mode run is computed fresh and answered at once with `status`
    `ready` or `failed` (`error`, `error_code`) and nothing is kept: no
    `result_url`, `expires_at` or `result_id`, and its `run_key` (`fresh-...`)
    names the variant but cannot be read back. Each such run, a retry
    included, costs one filtered run of the caller's daily allowance for the
    report and of the identity's and the artifact's hourly limits (`429`).
    Filters must be ones the entry (`reader_filters`), the approved contract
    and the metric owner's live policy all allow (`403 filter_not_allowed`);
    values are typed and never coerced (`422 invalid_filters`). A sql entry
    that declares parameters takes `params` instead (`422
    invalid_parameter_value`, `parameter_out_of_range`, `unexpected_parameter`).
    Otherwise it counts against the artifact's and the data identity's hourly
    filtered-run budgets and the daily refresh cap (`429`); a cache hit or a
    wait on an in-flight run costs nothing.
    """
    cancel = threading.Event()
    return await _until_disconnected(
        request, cancel, partial(_filtered_run_response, artifact_id, name, body, request, ctx, cancel)
    )


def _filtered_run_response(
    artifact_id: str,
    name: str,
    body: ArtifactFilteredRunRequest,
    request: Request,
    ctx: Any,
    cancel: threading.Event,
) -> Response:
    status, payload = _filtered_run_answer(artifact_id, name, body, request, ctx, cancel)
    return _model_response(ArtifactFilteredRun, payload, status)


def _filtered_run_answer(
    artifact_id: str,
    name: str,
    body: ArtifactFilteredRunRequest,
    request: Request,
    ctx: Any,
    cancel: threading.Event,
) -> tuple[int, dict]:
    from app.artifacts.reader_auth import browser_reader
    from src.artifacts.agent_access import artifact_identity, run_variant
    from src.artifacts.code_review import as_seen_at
    from src.artifacts.compute import HttpOrigin
    from src.artifacts.filtered_runs import filtered_runs

    user, pub, level = ctx
    head = pub.get("head_version")
    pub = as_seen_at(pub, level)
    try:
        _require_reader_data_parity(user, pub)
        _hold_filtered_viewer_data(pub)
        fresh = run_variant(
            pub,
            name,
            filters=body.filters,
            time_range=body.time_range,
            params=body.params,
            level=level,
            viewer=user,
            origin=HttpOrigin(request),
            cancel=cancel,
            head=head,
        )
        if fresh is not None:
            return 200, {**fresh, **artifact_identity(pub)}
        status, payload, plan = filtered_runs("agent_access").admit(
            pub,
            name,
            body.filters,
            body.time_range,
            viewer=user if isinstance(user, dict) else None,
            requested_by=human_id(user),
            http_request=request,
            raw_params=body.params,
            reader=browser_reader(request, user),
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="artifact.data.filtered_run",
        resource=pub["id"],
        params={
            "query": name,
            "filter_keys": list(plan.filter_keys),
            "time_range": plan.used_range,
            "param_names": list(plan.param_names),
            "run_key": plan.run_key,
            "status": payload["status"],
        },
    )
    return status, _run_surface(pub, artifact_id, name, plan.run_key, payload)


@router.get(
    "/{artifact_id}/data/{name}/runs/{run_key}",
    response_model=ArtifactFilteredRun,
    response_model_exclude_unset=True,
    responses={202: {"model": ArtifactFilteredRun, "description": "The run is still in flight."}},
)
def get_filtered_run(
    artifact_id: str,
    name: str,
    run_key: str,
    request: Request,
    response: Response,
    ctx: Any = Depends(_require_agent_read),
) -> dict:
    """One filtered run's state: `202` while it runs, `200` with rows and the
    verification projection when ready (or failed, with `error`). Only the
    principal that started the run can read it; an expired run is
    `404 run_not_found`. Every serve re-checks the artifact's access, the
    approval, the owner's live policy and the identity's table grants. A
    `fresh-...` key names a run computed on read, which is never kept:
    `404 run_not_found`."""
    from app.artifacts.reader_auth import browser_reader
    from src.artifacts.agent_access import FRESH_RUN_PREFIX
    from src.artifacts.code_review import as_seen_at
    from src.artifacts.filtered_runs import filtered_runs

    user, pub, level = ctx
    pub = as_seen_at(pub, level)
    try:
        _require_reader_data_parity(user, pub)
        _hold_filtered_viewer_data(pub)
        if run_key.startswith(FRESH_RUN_PREFIX):
            raise ArtifactError(
                "run_not_found",
                404,
                "a run computed on read is not kept, so it cannot be read back",
                hint="run the filters again to compute a fresh result",
            )
        payload = filtered_runs("agent_access").result(
            pub,
            name,
            run_key,
            viewer=user if isinstance(user, dict) else None,
            http_request=request,
            reader=browser_reader(request, user),
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    response.status_code = 202 if payload["status"] == "running" else 200
    return _run_surface(pub, artifact_id, name, run_key, payload)


# ---------------------------------------------------------------------------
# the viewer-data security review (src/artifacts/code_review.py)
# ---------------------------------------------------------------------------
class CodeReviewRerun(BaseModel):
    version: int | None = Field(default=None, ge=1)


def _require_version_exists(pub: dict, version: int | None) -> None:
    if version is None:
        return
    from src.repositories import artifacts_repo

    row = artifacts_repo().get_version(pub["id"], int(version))
    if row is None or row.get("state") != "live":
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": f"no live version {version}"})


@router.get("/{artifact_id}/code-review", response_model=ArtifactCodeReview, response_model_exclude_unset=True)
def get_code_review(version: int | None = Query(default=None, ge=1), ctx: Any = Depends(_require_manage)) -> dict:
    """The security review ``viewer``-mode data waits for, for one version
    (the head by default): state, findings, reviewer, the admin's note, and
    whether the version's publisher is an approved live-data author. Editors
    and admins — the reader page only says whether data is held."""
    from src.artifacts import code_review

    _user, pub, _level = ctx
    _require_version_exists(pub, version)
    return code_review.status(pub, version)


@router.post("/{artifact_id}/code-review/rerun", response_model=ArtifactCodeReview, response_model_exclude_unset=True)
def rerun_code_review(
    body: CodeReviewRerun | None = None, ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)
) -> dict:
    """Ask for a fresh review. An Editor may re-run only a FAILED check
    (``error``), one that never ran, or one stuck ``pending``; an admin may
    re-run any state (``403 code_review_rerun_forbidden`` otherwise,
    ``409 code_review_in_progress`` while one is running)."""
    from app.auth.access import is_admin_session
    from src.artifacts import code_review

    user, pub, _level = ctx
    number = body.version if body else None
    _require_version_exists(pub, number)
    as_admin = is_admin_session(user)
    try:
        out = code_review.rerun(pub, number=number, is_admin=as_admin)
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="artifact.code_review.rerun",
        resource=pub["id"],
        params={"version": out["version"], "previous_state": out["previous_state"], "as_admin": as_admin},
    )
    return out


__all__ = ["ArtifactCreate", "VersionSubmit", "WebhookCreate", "router"]
