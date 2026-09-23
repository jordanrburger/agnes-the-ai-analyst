"""Publications — main-origin REST API (spec §13, plan Task 6).

**Postgres-only** (A3 PG-first ratchet). Every route resolves the service
through :func:`_service`, which builds ``src.artifacts.service.service()``
— itself resolving ``publications_repo()`` (PG-only) before anything else, so
on a DuckDB-backed instance the FIRST thing that happens is
``RequiresPostgresBackend``, translated by ``app/main.py`` into a typed
``501`` before any request body is even inspected. When the repo resolves
fine (Postgres) but the object store is not configured, :func:`_service`
turns that into a clean ``503`` — never an unhandled 500 either way.

Gates (spec §7 table, ``app.artifacts.access``):

- ``GET/POST /api/publications`` — any signed-in caller (a restricted
  ``AgentPrincipal`` may publish; ``human_id()`` resolves it to its owner).
- Everything under ``/{publication_id}`` — ``require_publication_level(...)``,
  which answers ``404 publication_not_found`` (never ``403``) when the
  caller cannot see the row at all — the same existence non-leak as
  ``app/api/sharing.py``.
- ``/api/admin/publications/*`` lives in ``app/api/publications_admin.py``.
- Comment routes live in ``app/api/publication_comments.py``.

``PublicationError`` (``src/artifacts/errors.py``) is translated to
``HTTPException(status_code=exc.status, detail=exc.as_dict())`` at every
route — one mapping, reused by every surface that calls the service.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.artifacts import access as pub_access
from app.artifacts.access import human_id, require_publication_level
from app.auth.dependencies import get_current_user
from app.instance_config import publications_config
from src.artifacts.errors import PublicationError
from src.artifacts.service import public_webhook
from src.audit_helpers import log_safe

router = APIRouter(prefix="/api/artifacts", tags=["artifacts"])

# Built once at import time (ruff B008: a `Depends(...)` default must not be
# a function CALL) — same pattern as `require_chat_access` in
# `app/api/chat_session_files.py`.
_require_read = require_publication_level("read")
_require_manage = require_publication_level("manage")
_require_owner = require_publication_level("owner")


def _service() -> Any:
    """Resolve the service AS A DEPENDENCY — see module docstring.

    Not inside the handler body: FastAPI solves dependencies before it
    validates the request body, so a DuckDB-backed instance answers the
    typed ``501`` (or an unconfigured bucket the clean ``503``) before any
    field of the payload is even looked at.
    """
    from src.artifacts.service import service
    from src.artifacts.store import PublicationsStoreUnavailable

    try:
        return service()
    except PublicationsStoreUnavailable as exc:
        raise HTTPException(status_code=503, detail={"error": "storage_unavailable", "message": str(exc)}) from exc


def _translate(exc: PublicationError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.as_dict())


def _actor(user: Any, *, level: str | None = None) -> dict:
    """The dict shape every ``PublicationsService`` method takes as ``actor``.

    ``level`` (already resolved by ``require_publication_level``) lets the
    service skip a second group/grant lookup — see
    ``PublicationsService._level``.
    """
    out: dict[str, Any] = {"id": human_id(user), "agent_id": getattr(user, "agent_id", None)}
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


class PublicationCreate(BaseModel):
    title: str | None = Field(default=None, max_length=500)
    html: str | None = None
    markdown: str | None = None
    markdown_source: str | None = None
    visibility: Literal["instance", "public"] | None = None
    instance_audience: Literal["everyone", "shared"] | None = None
    accept_versions_mode: Literal["off", "anyone", "shared"] | None = None
    comments_mode: Literal["anyone", "shared", "off"] | None = None
    reader_menu: bool | None = None
    password: str | None = None
    design_system: str | None = None
    queries: list[dict] | None = None
    # Wave 3: the version's summary and keywords (``src/artifacts/summaries.py``
    # enforces the bounds and normalization; the loose caps here only stop an
    # absurd body before it reaches the service).
    summary: str | None = Field(default=None, max_length=4000)
    keywords: list[str] | None = Field(default=None, max_length=200)

    def content(self) -> dict:
        return _content_of(self.html, self.markdown, self.markdown_source)


class VersionSubmit(BaseModel):
    html: str | None = None
    markdown: str | None = None
    markdown_source: str | None = None
    title: str | None = Field(default=None, max_length=500)
    note: str | None = Field(default=None, max_length=500)
    base_version: int
    design_system: str | None = None
    queries: list[dict] | None = None
    # Wave 3: the version's summary and keywords (``src/artifacts/summaries.py``
    # enforces the bounds and normalization; the loose caps here only stop an
    # absurd body before it reaches the service).
    summary: str | None = Field(default=None, max_length=4000)
    keywords: list[str] | None = Field(default=None, max_length=200)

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
    instance_audience: Literal["everyone", "shared"] | None = None
    accept_versions_mode: Literal["off", "anyone", "shared"] | None = None
    comments_mode: Literal["anyone", "shared", "off"] | None = None
    readership_enabled: bool | None = None

    def fields(self) -> dict:
        return {k: v for k, v in self.model_dump().items() if v is not None}


class WebhookCreate(BaseModel):
    url: str
    events: list[str]


class VisibilityUpdate(BaseModel):
    visibility: Literal["instance", "public"]


class PasswordUpdate(BaseModel):
    password: str


class HeadUpdate(BaseModel):
    mode: Literal["latest", "pinned"]
    number: int | None = None


class InvitationCreate(BaseModel):
    name: str = Field(max_length=120)
    may_propose: bool = True


class InvitationUpdate(BaseModel):
    may_propose: bool


class PromoteBody(BaseModel):
    expected_head: int | None = None


# ---------------------------------------------------------------------------
# collection (no publication_id yet)
# ---------------------------------------------------------------------------
ListView = Literal["mine", "shared", "all", "instance"]
ListSort = Literal["updated", "created", "opens", "title"]


def _normalized_tag_or_400(tag: str) -> str:
    from src.repositories.artifact_user_tags_pg import InvalidTag, normalize_tag

    try:
        return normalize_tag(tag)
    except InvalidTag as exc:
        raise HTTPException(status_code=400, detail={"error": "invalid_tag", "message": str(exc)}) from exc


def _normalized_keyword_or_400(keyword: str) -> str | None:
    from src.artifacts.summaries import normalize_keywords

    try:
        normalized = normalize_keywords([keyword]) or []
    except PublicationError as exc:
        raise _translate(exc) from exc
    return normalized[0] if normalized else None


@router.get("")
async def list_publications(
    view: ListView = "all",
    status: Literal["draft", "final", "trashed"] | None = None,
    q: str | None = Query(default=None, max_length=200),
    tag: str | None = Query(default=None, max_length=200),
    keyword: str | None = Query(default=None, max_length=200),
    has_live_data: bool | None = None,
    include_trashed: bool = True,
    sort: ListSort = "updated",
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: Any = Depends(get_current_user),
    svc: Any = Depends(_service),
) -> dict:
    """One page of the caller's artifacts list.

    ``view``: ``mine`` (owned), ``shared`` (readable through a group grant, a
    contribute/manage level or instance-wide visibility, not owned), ``all``
    (both — the default), ``instance`` (every artifact; admins only, ``403``
    otherwise). ``q`` searches title, owner name/email, the caller's own
    tags and the head version's summary and keywords; ``tag`` filters to one
    of the caller's tags, ``keyword`` to one keyword of the head version.
    Each row adds ``owner_name``, ``owner_email``, ``via_group_ids``,
    ``open_comments``, ``open_proposals``, ``opens_total``/``opens_unique``
    (``null`` unless readership is on and the caller may see it),
    ``my_tags`` and ``head_summary``/``head_keywords``/``head_summary_source``.
    """
    uid = human_id(user)
    is_admin = pub_access._is_admin(user)
    if view == "instance" and not is_admin:
        raise HTTPException(
            status_code=403,
            detail={"error": "admin_required", "message": "the instance-wide view is for admins"},
        )
    rows, total = svc.repo.list_view(
        uid,
        group_ids=pub_access._group_ids(uid),
        view=view,
        is_admin=is_admin,
        q=q,
        tag=_normalized_tag_or_400(tag) if tag else None,
        keyword=_normalized_keyword_or_400(keyword) if keyword else None,
        status=status,
        include_trashed=include_trashed,
        has_live_data=has_live_data,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return {
        "data": [svc._decorated(row) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
        "view": view,
    }


@router.get("/tags")
async def list_my_tags(user: Any = Depends(get_current_user), svc: Any = Depends(_service)) -> dict:
    """The caller's own artifact tags with how many artifacts carry each.

    Tags are private: this only ever returns the caller's labels. The
    ``_service`` dependency runs first so a DuckDB-backed instance answers
    the same typed ``501`` as every other artifacts route.
    """
    from src.repositories import artifact_user_tags_repo

    return {"data": artifact_user_tags_repo().list_tags(human_id(user))}


class TagsUpdate(BaseModel):
    """``tags`` replaces the caller's set; ``add``/``remove`` apply on top."""

    tags: list[str] | None = Field(default=None, max_length=100)
    add: list[str] = Field(default_factory=list, max_length=100)
    remove: list[str] = Field(default_factory=list, max_length=100)


@router.post("", status_code=201)
async def create_publication(
    body: PublicationCreate, user: Any = Depends(get_current_user), svc: Any = Depends(_service)
) -> dict:
    cfg = publications_config()
    try:
        pub = svc.create(
            actor=_actor(user),
            title=body.title,
            content=body.content(),
            visibility=body.visibility or cfg["default_visibility"],
            instance_audience=body.instance_audience or "shared",
            accept_versions_mode=body.accept_versions_mode or "off",
            comments_mode=body.comments_mode or "anyone",
            reader_menu=cfg["reader_menu_default"] if body.reader_menu is None else body.reader_menu,
            password=body.password,
            design_system_ref=body.design_system,
            queries=body.queries,
            summary=body.summary,
            keywords=body.keywords,
        )
    except PublicationError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="publication.create",
        resource=pub["id"],
        params={"visibility": pub["visibility"], "source_type": pub.get("source_type")},
    )
    return pub


# ---------------------------------------------------------------------------
# one publication
# ---------------------------------------------------------------------------
@router.get("/{publication_id}")
async def get_publication(ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> dict:
    _user, pub, _level = ctx
    return {**svc._decorated(pub), **svc.head_summary(pub)}


@router.patch("/{publication_id}")
async def update_publication_settings(
    body: SettingsUpdate, ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)
) -> dict:
    user, pub, level = ctx
    fields = body.fields()
    try:
        updated = svc.update_settings(actor=_actor(user, level=level), publication_id=pub["id"], **fields)
    except PublicationError as exc:
        raise _translate(exc) from exc
    log_safe(user_id=human_id(user), action="publication.settings.update", resource=pub["id"], params=fields)
    return updated


@router.put("/{publication_id}/visibility")
async def set_visibility(
    body: VisibilityUpdate, ctx: Any = Depends(_require_owner), svc: Any = Depends(_service)
) -> dict:
    user, pub, level = ctx
    try:
        updated = svc.set_visibility(
            actor=_actor(user, level=level), publication_id=pub["id"], visibility=body.visibility
        )
    except PublicationError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="publication.visibility.update",
        resource=pub["id"],
        params={"visibility": body.visibility},
    )
    return updated


@router.put("/{publication_id}/password")
async def set_password(body: PasswordUpdate, ctx: Any = Depends(_require_owner), svc: Any = Depends(_service)) -> dict:
    user, pub, level = ctx
    try:
        updated = svc.set_password(actor=_actor(user, level=level), publication_id=pub["id"], password=body.password)
    except PublicationError as exc:
        raise _translate(exc) from exc
    log_safe(user_id=human_id(user), action="publication.password.set", resource=pub["id"], params={})
    return updated


@router.delete("/{publication_id}/password", status_code=204)
async def clear_password(ctx: Any = Depends(_require_owner), svc: Any = Depends(_service)) -> None:
    user, pub, level = ctx
    try:
        svc.set_password(actor=_actor(user, level=level), publication_id=pub["id"], password=None)
    except PublicationError as exc:
        raise _translate(exc) from exc
    log_safe(user_id=human_id(user), action="publication.password.clear", resource=pub["id"], params={})


@router.post("/{publication_id}/rotate-link")
async def rotate_link(ctx: Any = Depends(_require_owner), svc: Any = Depends(_service)) -> dict:
    user, pub, level = ctx
    try:
        updated = svc.rotate_link(actor=_actor(user, level=level), publication_id=pub["id"])
    except PublicationError as exc:
        raise _translate(exc) from exc
    log_safe(user_id=human_id(user), action="publication.link.rotate", resource=pub["id"], params={})
    return updated


@router.delete("/{publication_id}", status_code=204)
async def trash_publication(ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)) -> None:
    user, pub, level = ctx
    try:
        svc.trash(actor=_actor(user, level=level), publication_id=pub["id"])
    except PublicationError as exc:
        raise _translate(exc) from exc
    log_safe(user_id=human_id(user), action="publication.trash", resource=pub["id"], params={})


@router.post("/{publication_id}/restore")
async def restore_publication(ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)) -> dict:
    user, pub, level = ctx
    try:
        updated = svc.restore(actor=_actor(user, level=level), publication_id=pub["id"])
    except PublicationError as exc:
        raise _translate(exc) from exc
    log_safe(user_id=human_id(user), action="publication.restore", resource=pub["id"], params={})
    return updated


@router.delete("/{publication_id}/purge", status_code=204)
async def purge_publication(ctx: Any = Depends(_require_owner), svc: Any = Depends(_service)) -> None:
    user, pub, level = ctx
    try:
        svc.purge(actor=_actor(user, level=level), publication_id=pub["id"])
    except PublicationError as exc:
        raise _translate(exc) from exc
    log_safe(user_id=human_id(user), action="publication.purge", resource=pub["id"], params={})


# ---------------------------------------------------------------------------
# versions
# ---------------------------------------------------------------------------
@router.post("/{publication_id}/versions", status_code=201)
async def submit_version(body: VersionSubmit, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> dict:
    user, pub, level = ctx
    try:
        v = svc.submit_version(
            actor=_actor(user, level=level),
            publication_id=pub["id"],
            content=body.content(),
            note=body.note,
            base_version=body.base_version,
            title=body.title,
            design_system_ref=body.design_system,
            queries=body.queries,
            summary=body.summary,
            keywords=body.keywords,
        )
    except PublicationError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="publication.version.submit",
        resource=pub["id"],
        params={"number": v["number"], "state": v["state"]},
    )
    return {**v, **svc.reader_urls(pub)}


@router.get("/{publication_id}/versions")
async def list_versions(ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> dict:
    from app.artifacts.access import at_least

    user, pub, level = ctx
    uid = human_id(user)
    states = ("live", "proposed") if at_least(level, "manage") else ("live",)
    versions = svc.repo.list_versions(pub["id"], states=states)
    if not at_least(level, "contribute"):
        versions = [v for v in versions if v["state"] == "live" or v.get("author_user_id") == uid]
    for v in versions:
        v["outdated"] = bool(
            v["state"] == "proposed"
            and v.get("base_version") is not None
            and v["base_version"] < (pub.get("head_version") or 0)
        )
    return {"data": versions, "head_version": pub.get("head_version")}


@router.get("/{publication_id}/versions/{number}")
async def get_version(number: int, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> dict:
    from src.artifacts.errors import NotFound

    _user, pub, _level = ctx
    version = svc.repo.get_version(pub["id"], number)
    if version is None:
        raise _translate(NotFound(f"no such version: v{number}"))
    return version


@router.patch("/{publication_id}/versions/{number}/summary")
async def set_version_summary(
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
        return svc.set_version_summary(
            actor=_actor(user, level=level), publication_id=pub["id"], number=number, **fields
        )
    except PublicationError as exc:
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


@router.post("/{publication_id}/versions/{number}/summary/suggest")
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
    config = publications_config()
    try:
        # Permission first — a caller who may not edit never spends a slot.
        svc.require_summary_editor(actor=actor, publication_id=pub["id"], number=number)
        _check_suggest_rate(str(actor["id"]), config["summaries_suggest_per_minute"])
        return suggest_summary(
            svc,
            actor=actor,
            publication_id=pub["id"],
            number=number,
            timeout_s=float(config["summaries_suggest_timeout_seconds"]),
        )
    except SuggestionUnavailable as exc:
        raise HTTPException(status_code=exc.status, detail={"error": exc.code, "message": exc.message}) from exc
    except PublicationError as exc:
        raise _translate(exc) from exc


@router.post("/{publication_id}/versions/{number}/promote")
async def promote_version(
    number: int,
    body: PromoteBody,
    ctx: Any = Depends(_require_manage),
    svc: Any = Depends(_service),
) -> dict:
    user, pub, level = ctx
    try:
        promoted = svc.promote(
            actor=_actor(user, level=level), publication_id=pub["id"], number=number, expected_head=body.expected_head
        )
    except PublicationError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user), action="publication.version.promote", resource=pub["id"], params={"number": number}
    )
    return {**promoted, **svc.reader_urls(pub)}


@router.delete("/{publication_id}/versions/{number}", status_code=204)
async def delete_version(number: int, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> None:
    user, pub, level = ctx
    try:
        version = svc.repo.get_version(pub["id"], number)
        if version is not None and version["state"] == "proposed":
            svc.reject_or_withdraw(actor=_actor(user, level=level), publication_id=pub["id"], number=number)
            action = "publication.version.reject"
        else:
            svc.delete_live_version(actor=_actor(user, level=level), publication_id=pub["id"], number=number)
            action = "publication.version.delete"
    except PublicationError as exc:
        raise _translate(exc) from exc
    log_safe(user_id=human_id(user), action=action, resource=pub["id"], params={"number": number})


@router.put("/{publication_id}/head")
async def set_head(body: HeadUpdate, ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)) -> dict:
    user, pub, level = ctx
    try:
        updated = svc.set_head(
            actor=_actor(user, level=level), publication_id=pub["id"], mode=body.mode, number=body.number
        )
    except PublicationError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="publication.head.pin",
        resource=pub["id"],
        params={"mode": body.mode, "number": body.number},
    )
    return updated


@router.get("/{publication_id}/diff/{spec}")
async def diff_versions(
    spec: str,
    fmt: Literal["unified", "json", "html"] = "unified",
    ctx: Any = Depends(_require_read),
    svc: Any = Depends(_service),
):
    from fastapi.responses import PlainTextResponse, Response

    _user, pub, _level = ctx
    a_raw, sep, b_raw = spec.partition("..")
    if not sep or not a_raw.isdigit() or not b_raw.isdigit():
        raise HTTPException(
            status_code=400, detail={"error": "invalid_content", "message": "diff spec must be '<a>..<b>'"}
        )
    try:
        content_type, body = svc.diff(pub["id"], int(a_raw), int(b_raw), fmt)
    except PublicationError as exc:
        raise _translate(exc) from exc
    if content_type.startswith("application/json"):
        return Response(content=body, media_type=content_type)
    return PlainTextResponse(content=body, media_type=content_type)


class EmbedCodesBody(BaseModel):
    versions: list[int] = Field(min_length=1, max_length=2)


@router.post("/{publication_id}/embed-codes")
async def mint_embed_codes(body: EmbedCodesBody, ctx: Any = Depends(_require_read)):
    """One-time codes that let the compare modal frame ``/v/{n}/embed``.

    The modal lives on this origin and frames the READER host. A browser does
    not send the reader host's ``pub_session`` cookie into a frame whose
    top-level page is another site, so without this an instance-only artifact
    could only ever show the embed gate there. Each code is:

    * single-use (the reader host redeems it with a get-and-delete),
    * alive for ``EMBED_CODE_TTL_SECONDS`` (120 s),
    * bound to this artifact, ONE version, the caller and the reader host,
      and read-only (the embed has no menu, no data token, no write route);
    * stored hashed (``embed_code_key``) and never logged.

    The reader host re-checks the caller's CURRENT access and that the
    artifact is not trashed when the code is spent, so a code outlives
    neither a revoked grant nor the bin. A proposal is only codeable by a
    manager or its author — the same rule as the reader's version view — and
    answers ``404 version_not_found`` otherwise, like an unknown number.
    A UI helper only: an agent or a script reads a version through
    ``/versions/{n}`` or the reader host with its own credentials.
    """
    import json as _json

    from fastapi.responses import JSONResponse

    from app import instance_config
    from app.artifacts.access import at_least
    from app.artifacts.reader_auth import EMBED_CODE_TTL_SECONDS
    from app.auth.session_principal import PRINCIPAL_TYPES
    from app.coordination.factory import coordination
    from src.artifacts.secrets import embed_code_key, new_handoff_code
    from src.repositories import publications_repo

    user, pub, level = ctx
    config = instance_config.publications_config()
    host = (config.get("host") or "").strip().lower().rstrip(".")
    if not config.get("enabled") or not host:
        raise HTTPException(status_code=404, detail={"error": "publications_disabled"})
    if pub.get("status") == "trashed":
        raise HTTPException(status_code=404, detail={"error": "publication_not_found"})
    # A restricted principal (agent, data-app viewer, shared session) would
    # be redeemed as its HUMAN on the reader host — wider than its own scope.
    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(status_code=403, detail={"error": "embed_codes_interactive_only"})

    uid = human_id(user)
    repo = publications_repo()
    numbers = list(dict.fromkeys(int(n) for n in body.versions))
    for number in numbers:
        version = repo.get_version(pub["id"], number)
        visible = version is not None and version["state"] != "reserved"
        if visible and version["state"] == "proposed":
            visible = at_least(level, "manage") or str(version.get("author_user_id") or "") == uid
        if not visible:
            raise HTTPException(status_code=404, detail={"error": "version_not_found", "number": number})

    codes: dict[str, str] = {}
    backend = coordination()
    for number in numbers:
        code = new_handoff_code()
        payload = {
            "publication_id": str(pub["id"]),
            "share_id": str(pub["share_id"]),
            "number": number,
            "user_id": uid,
            "host": host,
            "read_only": True,
        }
        backend.kv_set(embed_code_key(code), _json.dumps(payload), ttl_s=EMBED_CODE_TTL_SECONDS)
        codes[str(number)] = code
    return JSONResponse({"codes": codes, "expires_in": EMBED_CODE_TTL_SECONDS}, headers={"cache-control": "no-store"})


# ---------------------------------------------------------------------------
# invitations
# ---------------------------------------------------------------------------
@router.get("/{publication_id}/invitations")
async def list_invitations(ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)) -> dict:
    _user, pub, _level = ctx
    return {"data": [svc._public_invitation(i) for i in svc.repo.invitations_for(pub["id"])]}


@router.post("/{publication_id}/invitations", status_code=201)
async def create_invitation(
    body: InvitationCreate, ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)
) -> dict:
    user, pub, level = ctx
    try:
        invitation = svc.create_invitation(
            actor=_actor(user, level=level), publication_id=pub["id"], name=body.name, may_propose=body.may_propose
        )
    except PublicationError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="publication.invitation.create",
        resource=pub["id"],
        params={"invitation_id": invitation["id"], "may_propose": body.may_propose},
    )
    return invitation


@router.patch("/{publication_id}/invitations/{invitation_id}")
async def update_invitation(
    invitation_id: str,
    body: InvitationUpdate,
    ctx: Any = Depends(_require_manage),
    svc: Any = Depends(_service),
) -> dict:
    user, pub, level = ctx
    try:
        invitation = svc.update_invitation(
            actor=_actor(user, level=level),
            publication_id=pub["id"],
            invitation_id=invitation_id,
            may_propose=body.may_propose,
        )
    except PublicationError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="publication.invitation.update",
        resource=pub["id"],
        params={"invitation_id": invitation_id, "may_propose": body.may_propose},
    )
    return invitation


@router.delete("/{publication_id}/invitations/{invitation_id}", status_code=204)
async def revoke_invitation(
    invitation_id: str, ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)
) -> None:
    user, pub, level = ctx
    try:
        svc.revoke_invitation(actor=_actor(user, level=level), publication_id=pub["id"], invitation_id=invitation_id)
    except PublicationError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="publication.invitation.revoke",
        resource=pub["id"],
        params={"invitation_id": invitation_id},
    )


# ---------------------------------------------------------------------------
# personal tags
# ---------------------------------------------------------------------------


@router.put("/{publication_id}/tags")
async def set_my_tags(body: TagsUpdate, ctx: Any = Depends(_require_read)) -> dict:
    """Set the caller's private tags on one artifact they can read.

    ``_require_read`` is the access check: an artifact the caller cannot
    read is the usual ``404 publication_not_found``, so a tag can never be
    used to probe for one. Tag values are the caller's own content and never
    enter the audit row — the route's declared action is all that is logged.
    """
    from src.repositories import artifact_user_tags_repo
    from src.repositories.artifact_user_tags_pg import InvalidTag

    user, pub, _level = ctx
    try:
        tags = artifact_user_tags_repo().update_tags(
            human_id(user), pub["id"], replace=body.tags, add=body.add, remove=body.remove
        )
    except InvalidTag as exc:
        raise HTTPException(status_code=400, detail={"error": "invalid_tag", "message": str(exc)}) from exc
    return {"publication_id": pub["id"], "tags": tags}


# ---------------------------------------------------------------------------
# readership (wave 2 Task 5, spec §3)
# ---------------------------------------------------------------------------


@router.get("/{publication_id}/reads")
async def get_reads(ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)) -> dict:
    """Manage-only: recent reads plus the summary counts (spec §3).

    Not audited beyond the route's own read posture — this exposes nothing
    an owner/manager couldn't already infer from the publication itself.
    """
    _user, pub, _level = ctx
    try:
        return svc.reads_summary(pub["id"])
    except PublicationError as exc:
        raise _translate(exc) from exc


# ---------------------------------------------------------------------------
# change webhooks (wave 2 Task 5, spec §3)
# ---------------------------------------------------------------------------


@router.get("/{publication_id}/webhooks")
async def list_webhooks(ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)) -> dict:
    _user, pub, _level = ctx
    try:
        # Serialized again at the edge: the signing key must not ride out even
        # if a service implementation hands a raw row up.
        return {"data": [public_webhook(w) for w in svc.list_webhooks(pub["id"])]}
    except PublicationError as exc:
        raise _translate(exc) from exc


@router.post("/{publication_id}/webhooks", status_code=201)
async def create_webhook(
    body: WebhookCreate, ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)
) -> dict:
    user, pub, level = ctx
    try:
        webhook = svc.create_webhook(
            actor=_actor(user, level=level), publication_id=pub["id"], url=body.url, events=body.events
        )
    except PublicationError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="artifact.webhook.create",
        resource=pub["id"],
        params={"webhook_id": webhook["id"], "events": webhook.get("events")},
    )
    return public_webhook(webhook)


@router.delete("/{publication_id}/webhooks/{webhook_id}", status_code=204)
async def delete_webhook(webhook_id: str, ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)) -> None:
    user, pub, _level = ctx
    try:
        svc.delete_webhook(publication_id=pub["id"], webhook_id=webhook_id)
    except PublicationError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="artifact.webhook.delete",
        resource=pub["id"],
        params={"webhook_id": webhook_id},
    )


@router.post("/{publication_id}/webhooks/{webhook_id}/test")
async def send_webhook_test(webhook_id: str, ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)) -> dict:
    """Send one ``kinds: ["test"]`` delivery now; answer how the receiver took it.

    ``200`` whether or not the receiver accepted it — ``{status_code, ok,
    error, duration_ms}`` is the result being asked for, and a refused or
    unreachable receiver is part of that answer rather than an API error.
    Runs in the threadpool: the delivery is a blocking HTTP call bounded by
    the delivery timeout.
    """
    from starlette.concurrency import run_in_threadpool

    user, pub, _level = ctx
    try:
        result = await run_in_threadpool(svc.send_test_webhook, publication_id=pub["id"], webhook_id=webhook_id)
    except PublicationError as exc:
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
class DataSettingsUpdate(BaseModel):
    data_mode: Literal["none", "shared", "viewer"] | None = None
    data_identity_user_id: str | None = None
    refresh_min_interval_s: int | None = None
    remote_allowed: bool | None = None
    public_snapshot_allowed: bool | None = None

    def fields(self) -> dict:
        return {k: v for k, v in self.model_dump().items() if v is not None}


@router.get("/{publication_id}/data-settings")
async def get_data_settings(ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)) -> dict:
    _user, pub, _level = ctx
    return svc.data_settings(pub["id"])


@router.put("/{publication_id}/data-settings")
async def set_data_settings(
    body: DataSettingsUpdate, ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)
) -> dict:
    user, pub, level = ctx
    fields = body.fields()
    try:
        updated = svc.set_data_settings(actor=_actor(user, level=level), publication_id=pub["id"], **fields)
    except PublicationError as exc:
        raise _translate(exc) from exc
    log_safe(user_id=human_id(user), action="publication.data_settings.update", resource=pub["id"], params=fields)
    return updated


@router.get("/{publication_id}/data")
async def get_data(ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> dict:
    """Manifest + current snapshots for scripts (CLI/MCP), main-origin —
    the reader-host counterpart lives under ``/_pub/p/{share_id}/data``.
    ``viewer`` mode has nothing to show here: a viewer-mode snapshot belongs
    to one reader's own refresh, which this route — caller-agnostic by
    ``require_publication_level`` — has no single viewer identity for.

    A ``shared`` artifact answers only while its backing account's audience
    covers the artifact's current audience — the same rule the reader host's
    data token enforces (``409 audience_exceeded`` otherwise)."""
    from src.artifacts.audience import require_audience
    from src.artifacts.live_data import live_data_service

    _user, pub, _level = ctx
    try:
        require_audience(pub)
    except PublicationError as exc:
        raise _translate(exc) from exc
    live = live_data_service()
    manifest = live.manifest_for(pub)
    snapshots = {
        entry["name"]: live.snapshot(pub, entry["name"])
        for entry in manifest["queries"]
        if pub.get("data_mode") == "shared"
    }
    return {**manifest, "snapshots": snapshots}


@router.post("/{publication_id}/data/refresh", status_code=202)
async def refresh_data(ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)) -> dict:
    """Enqueue a ``shared`` refresh under the backing account.

    Same gate as the reader host's refresh: the audience rule (``409
    audience_exceeded``), a ``shared`` data mode (``409 data_disabled`` /
    ``data_mode_mismatch``) and the author-set cadence — inside it the answer
    is ``429 refresh_too_soon`` with ``next_allowed_at``, since a script has
    no last-result panel to render instead."""
    from src.artifacts.audience import require_audience
    from src.artifacts.live_data import live_data_service, shared_refresh_pending

    user, pub, _level = ctx
    live = live_data_service()
    try:
        require_audience(pub)
        pending = shared_refresh_pending(live, pub)
    except PublicationError as exc:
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
        job_id = live.enqueue_refresh(pub["id"], human_id(user))
    except PublicationError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="publication.data.refresh",
        resource=pub["id"],
        params={"job_id": job_id},
    )
    return {"job_id": job_id}


__all__ = ["PublicationCreate", "VersionSubmit", "WebhookCreate", "router"]
