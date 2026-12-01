"""Library over REST — the same model the /library page renders.

Spec: docs/superpowers/specs/2026-09-15-desktop-web-ia-parity-design.md §5.1.
The serializer below is the ONE place that decides what leaves the server
(spec §2.3): `build_library_model` already splits every row into a
`LibraryRowModel(wire, page)` pair (`app/library_model.py`, Task 1) — `wire`
holds exactly the ten spec fields and `page` the template-only vocabulary
(stack endpoints, facet keys) that the Library page needs and a
PAT/CLI caller must never see. Emitting `row.wire` verbatim, rather than
re-projecting the row from scratch, is what keeps this an allowlist by
construction: a new template-only field on `page` cannot leak here merely
by existing, because nothing here reads `page` at all.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any, Literal

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.auth.dependencies import _get_db, get_current_user, require_session_token
from src.request_memo import request_memo_scope
from app.auth.read_scope import get_read_scope
from app.auth_context import AuthContext, build_auth_context
from app.cursor import check_limit, raise_invalid_cursor
from app.instance_config import get_instance_id
from app.library_model import (
    LIBRARY_DEFAULT_PAGE_SIZE,
    LIBRARY_MAX_PAGE_SIZE,
    REASON_ALREADY_MEMBER,
    REASON_INTERACTIVE_SESSION_REQUIRED,
    REASON_NOT_MEMBER,
    REASON_UNSUPPORTED_KIND,
    InvalidLibraryCursorError,
    LibraryQuery,
    LibraryRowModel,
    UnsupportedLibraryQueryError,
    _build_wire,
    _library_child_row,
    build_library_model,
    decode_library_cursor,
)
from app.library_page import (
    _LIBRARY_FACET_SEARCH_MAX,
    _LIBRARY_FOLDER_PEEK,
    _LIBRARY_MATCH_LIMIT,
    DEFAULT_LEDE,
    _entity_facet_spec,
    _has_connected_tools,
    _library_child_row_context,
    add_menu_flags,
    agents_using,
    data_apps_nav_enabled,
    facet_values,
    facts_repo_if_available,
    load_library_page,
    project_page_row,
    show_unverified_trust,
)
from src.collection_kinds import library_origin
from src.sharepoint_access.scope import ReadScope

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/library", tags=["library"])

#: `data_package` and `memory_domain` point at `app.api.stack_views` — the
#: grant-gated, member-facing drill-down readers (`view_data_package` /
#: `view_memory_domain`), NOT the admin-only CRUD routes in
#: `app.api.data_packages` / `app.api.memory_domains` (task-3-review I-3:
#: an earlier round wrote NEW payload functions here on the mistaken belief
#: that no non-admin reader existed, duplicating a projection that already
#: agreed with what the Library's own RBAC allows a caller to see).
#: `curated_detail_payload` only ever answers for `plugin` — see the
#: `kind == "plugin"` branch in `build_library_detail` for why the store's
#: `entity_detail_payload` is ALSO consulted for that one kind.
_DETAIL_BUILDERS: dict[str, str] = {
    "plugin": "app.api.marketplace:curated_detail_payload",
    "skill": "app.api.store:entity_detail_payload",
    "data_package": "app.api.stack_views:package_detail_payload",
    "memory_domain": "app.api.stack_views:domain_detail_payload",
    "data_app": "app.api.data_apps:app_detail_payload",
    "data_app_table": "app.services.library_app_tables:app_table_detail_payload",
    "recipe": "app.api.recipes:recipe_detail_payload",
    "files": "app.api.collections:collection_detail_payload",
    "mcp_source": "app.api.mcp_passthrough:source_detail_payload",
}

#: Wire kinds whose `_DETAIL_BUILDERS` target is id-only — no `(user,
#: conn)` — because it is a grant-gated MEMBER-facing reader (`app.api.
#: stack_views`) rather than one of this route's own kind-specific
#: `(item_id, user, conn)` payload functions. RBAC for it is already the
#: caller's row match in `get_library_item`, same as every other kind.
#: `memory_domain` used to be here too and no longer is: its items need a
#: per-item visibility check, so its payload takes the caller (see
#: `_PRINCIPAL_SAFE_DETAIL_KINDS`).
_ID_ONLY_DETAIL_KINDS = frozenset({"data_package"})

_PRINCIPAL_SAFE_DETAIL_KINDS = frozenset({"memory_domain", "mcp_source"})

#: The one wire message for every load_errors entry — deliberately generic
#: (never the raw exception text): the caller needs to know the response is
#: partial and which named section is short, not an internal error string
#: that could leak implementation detail to a PAT/CLI caller. Mirrors the
#: web page's own wording (`library.html`'s `library_load_errors` banner).
_LOAD_ERROR_MESSAGE = "could not be loaded"


def serialize_library_row(row: LibraryRowModel) -> dict:
    """The wire dict for one row — spec 5.1, and nothing else.

    A passthrough, not a projection: `row.wire` is already exactly the ten
    spec fields (`app.library_model._build_wire`). A `dict(...)` copy so a
    caller mutating the response body can never reach back into the model's
    own row.
    """
    return dict(row.wire)


def _wire_definitions(definitions: dict) -> dict:
    """`library_definitions` (page-only shape, and `{}` when the caller has
    nothing to show — `app.library_model`) mapped onto the spec's fixed
    four-key shape, which is present on every response regardless — a
    caller with no semantic layer at all still gets zeros and the default
    browse path, not a missing key.

    `browse_path`'s fallback (`/semantic-layer`, no query string) is the
    same destination the page's own `browse_href` falls back to when
    neither metrics nor glossary terms exist (`app/library_model.py`'s
    `browse_href` computation) — the `{}` branch here is exactly that
    all-empty case, so the two defaults agree by construction (task-2-review
    Finding 12)."""
    return {
        "semantic_models": definitions.get("model_count", 0),
        "metrics": definitions.get("metric_count", 0),
        "glossary_terms": definitions.get("glossary_count", 0),
        "browse_path": definitions.get("browse_href", "/semantic-layer"),
    }


def _wire_load_errors(load_errors: list) -> list[dict]:
    """`model["load_errors"]` (a list of section labels — `app.library_
    model`'s `_lost()`) mapped onto the spec's `{"section", "error"}` shape
    (ruling, fix round 1: additive on the envelope, spec §5.1). `error` is a
    fixed, generic message rather than the underlying exception text — see
    `_LOAD_ERROR_MESSAGE`."""
    return [{"section": label, "error": _LOAD_ERROR_MESSAGE} for label in load_errors]


def serialize_library_model(model: dict, auth: AuthContext, *, instance_id: str) -> dict:
    return {
        "generated_for": {
            "account_id": auth.account_id,
            "instance_id": instance_id,
            "credential": auth.credential,
        },
        "definitions": _wire_definitions(model["definitions"]),
        "counts": model["counts"],
        "tabs": [
            {
                "key": tab["key"],
                "label": tab["label"],
                "sections": [
                    {
                        "key": section["key"],
                        "label": section["label"],
                        "lede": section.get("lede", ""),
                        "total": section["total"],
                        "rows": [serialize_library_row(row) for row in section["rows"]],
                    }
                    for section in tab["sections"]
                ],
            }
            for tab in model["tabs"]
        ],
        "next_cursor": model.get("next_cursor"),
        # Additive (ruling, fix round 1) — see `_wire_load_errors`. Spec §5
        # clients must ignore unknown fields, so this cannot break an
        # existing consumer; it exists so a caller can tell a genuinely
        # partial Library apart from a small one (the same reason
        # `library.html` renders its own banner off this signal).
        "load_errors": _wire_load_errors(model.get("load_errors", [])),
    }


@router.get("")
def get_library(
    request: Request,
    tab: str | None = Query(None, description="knowledge | capabilities"),
    section: str | None = Query(None, description="Section key, e.g. data_package"),
    q: str = Query("", alias="query", description="Server-side search over the caller's rows"),
    filter_: list[str] = Query(default=[], alias="filter"),
    sort: str | None = Query(None),
    in_stack: bool = Query(False),
    # No `le=` here on purpose (Finding 9, task-2-review): FastAPI's own
    # range validation answers a bare `422` with no `{"error", "message"}`
    # body, which `cli.commands.library._render_typed_error` cannot parse —
    # it degrades to `request_failed` and drops the real reason. The
    # over-ceiling case is checked below instead (`app.cursor.check_limit`
    # — extracted here into the shared home `app/api/chat.py`'s two paging
    # routes also call, task-13 final-review I-3), so every paged route in
    # this family answers the identical typed `400 invalid_query`.
    limit: int = Query(LIBRARY_DEFAULT_PAGE_SIZE, ge=1),
    cursor: str | None = Query(None),
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """The caller's Library — the same rows `/library` renders, for the same
    authorization context (spec §2.3, §5.1).

    The response envelope is `{generated_for, definitions, counts, tabs,
    next_cursor, load_errors}`.

    `counts` and `tabs[].sections[].total` answer different questions on
    purpose: `counts` is the caller's WHOLE authorized Library (it does not
    move with `query`/`filter`/`section` — the inventory the web's tab bar
    is rendered from), while each section's `total` is the authorized
    matches for THIS request (what the web recomputes client-side as the
    reader narrows). A client showing "N results" must read `total`.
    `next_cursor` is a keyset position bound to this exact query shape —
    continue with the SAME parameters plus `cursor`; changing any of them
    answers `400 invalid_cursor`. `load_errors` is additive over the spec's
    original shape (ruling, fix round 1): a list of `{"section": str,
    "error": str}` naming a backing service that failed to enumerate —
    empty in the normal case. A non-empty list means the rest of the
    response is genuinely partial (some section may be short), not wrong;
    `agnes library list` prints one warning line per entry.
    """
    check_limit(limit, LIBRARY_MAX_PAGE_SIZE)
    library_query = LibraryQuery(
        tab=tab,
        section=section,
        query=q,
        filters=tuple(filter_),
        sort=sort,
        in_stack=in_stack,
        limit=limit,
        cursor=cursor,
    )
    # The cursor is a KEYSET position inside ONE ordered list (Devin Review
    # on #2529, round 7), and it fails CLOSED (round 8): malformed base64,
    # an older build's offset cursor, the wrong number of fields,
    # non-numeric coordinates, or a fingerprint from a differently
    # filtered/sorted Library all answer the typed `400 invalid_cursor` —
    # never a silent restart at page one, which is the one wrong answer a
    # paging client cannot detect. Decoded here so the refusal happens
    # before any row work; `build_library_model` decodes again (the same
    # function) so no caller can reach it with a half-checked cursor.
    try:
        decode_library_cursor(cursor, library_query)
    except InvalidLibraryCursorError:
        raise_invalid_cursor()

    auth = build_auth_context(user, request=request, conn=conn)
    try:
        model = build_library_model(auth, library_query, conn)
    except InvalidLibraryCursorError:
        raise_invalid_cursor()
    except UnsupportedLibraryQueryError as exc:
        raise HTTPException(status_code=400, detail={"error": "invalid_query", "message": str(exc)}) from exc

    return serialize_library_model(model, auth, instance_id=get_instance_id())


def _not_found() -> HTTPException:
    """The one `404 not_found` body for `GET /api/library/{kind}/{item_id}`
    — an unknown kind and an unknown/RBAC-hidden id answer identically
    (spec §5.2: existence must not leak), sharing the exact wording
    `agnes library show` renders (`cli.query_hints.library_not_found_hint`)."""
    from cli.query_hints import library_not_found_hint

    return HTTPException(status_code=404, detail={"error": "not_found", "message": library_not_found_hint()})


def _annotate_table_sync_state(detail: dict) -> None:
    """Fold each table's sync bookkeeping onto a data-package detail's
    `tables` list — spec §3.3 "data packages: tables and sync state".

    A Library-only enrichment layered on top of `app.api.stack_views.
    package_detail_payload`'s shared projection: the web's own
    /catalog/p/<slug> drill-down (the OTHER caller of that function) never
    asked for a sync-state column, so it stays out of the shared function
    and gets added here instead (task-3-review I-3's "add the sync_state/
    last_sync annotation on top").

    Reads `sync_state.last_sync` — the REAL column (`src/db.py`) — not
    `last_synced_at`, which does not exist on the table and left this field
    silently `None` for every table on every instance (task-3-review I-2).
    """
    from src.repositories import sync_state_repo

    sync_repo = sync_state_repo()
    for table in detail.get("tables", []):
        state = sync_repo.get_table_state(table["id"])
        table["sync_state"] = (state or {}).get("status")
        last_synced = (state or {}).get("last_sync")
        table["last_synced_at"] = last_synced.isoformat() if last_synced else None


def build_library_detail(kind: str, item_id: str, auth: AuthContext, conn: duckdb.DuckDBPyConnection) -> dict | None:
    """The kind's detail model — the same fields the web detail hero renders
    for that kind (spec §3.3): a plugin's version/tagline/use cases/inner
    skills-agents-commands-MCP servers, a data package's tables and sync
    state, a hosted app's state and URL, and so on per `_DETAIL_BUILDERS`.

    Resolved through each kind's OWN existing detail builder rather than a
    new query per kind — `GET /api/marketplace/curated/...`, `GET /api/
    store/entities/{id}`, `GET /api/data-packages/{slug}`, etc. already
    answer this for their kind, extracted into a plain function so every
    caller shares one implementation instead of two readers of the same row
    drifting apart.

    Raises the shared `_not_found()` for an unsupported kind or a kind whose
    builder returns ``None`` (the id doesn't exist, or exists but this
    builder's own — redundant, since the caller already matched a visible
    Library row — visibility check declines it).

    Returns ``None`` (detail WITHHELD, not "not found") for a restricted
    principal on a kind whose builder is owner-oriented — see the
    `isinstance(auth.user, dict)` guard below.
    """
    target = _DETAIL_BUILDERS.get(kind)
    if target is None:
        raise _not_found()
    if kind not in (_ID_ONLY_DETAIL_KINDS | _PRINCIPAL_SAFE_DETAIL_KINDS) and not isinstance(auth.user, dict):
        # A RESTRICTED principal (`app.auth.session_principal.
        # PRINCIPAL_TYPES` — an agent-scoped run reaches here with a live
        # `agent_session` token, which is NOT the `agent_pat` that
        # `_AGENT_PAT_ALLOWED_PREFIXES` refuses) carries no `["id"]`:
        # every principal-taking builder below subscripts the dict and
        # would 500, and — worse — the ones that re-derive access from
        # that human identity (`is_user_admin(user["id"])` in
        # `recipe_detail_payload`/`app_detail_payload`/
        # `entity_detail_payload`) would answer on the OWNER's authority,
        # exceeding the agent's intersection (Devin Review on #2529).
        # Withhold the detail model instead: the row and its access block
        # are already derived from the agent's own scope by
        # `build_library_model`, so the caller keeps a truthful — merely
        # less detailed — answer rather than either a crash or a read
        # wider than its scope. `_ID_ONLY_DETAIL_KINDS` is exempt because
        # its builders take `item_id` alone and never see a principal, and
        # `_PRINCIPAL_SAFE_DETAIL_KINDS` because those builders take the
        # principal and narrow on it themselves.
        return None
    module_path, _, func_name = target.partition(":")
    import importlib

    builder = getattr(importlib.import_module(module_path), func_name)
    if kind == "plugin":
        # A Library `plugin` row has TWO origins (task-3-review C-1):
        # a curated marketplace grant, whose id is the canonical
        # "<marketplace_id>/<plugin_name>" path
        # (`app/services/library_grants.py::granted_plugins`) — the same
        # key `LIBRARY_DISPATCH`'s add/remove templates and
        # `require_resource_access(MARKETPLACE_PLUGIN,
        # "{marketplace_id}/{plugin_name}")` use; or a store-published
        # plugin (`app/library_model.py`'s store-entity sweep over
        # `type_key in ("skill", "plugin", "agent")`), whose id is a bare
        # store entity id with no `/` at all — the only plugin class a
        # non-admin can author. Dispatch on the presence of `/`, never
        # unconditionally on the curated builder: a bare id partitions to
        # `(item_id, "", "")`, which the curated builder can only 404.
        marketplace_id, sep, plugin_name = item_id.partition("/")
        detail = builder(marketplace_id, plugin_name, auth.user, conn) if sep else None
        if detail is None:
            from app.api.store import entity_detail_payload

            detail = entity_detail_payload(item_id, auth.user, conn)
    elif kind in _ID_ONLY_DETAIL_KINDS:
        detail = builder(item_id)
    else:
        detail = builder(item_id, auth.user, conn)
    if detail is None:
        raise _not_found()
    detail = detail.model_dump() if hasattr(detail, "model_dump") else dict(detail)
    if kind == "data_package":
        _annotate_table_sync_state(detail)
    return detail


def _resolve_row(kind: str, item_id: str, auth: AuthContext, conn: duckdb.DuckDBPyConnection) -> LibraryRowModel:
    """The caller's own Library row for `kind`/`item_id`, or the shared
    `_not_found()` — the SAME lookup `get_library_item` (show) and the
    membership routes both need: an unknown kind, an unknown id, and an
    id this caller cannot see all answer identically (spec §5.1's
    RBAC-hidden-row rule).

    NOT cheap: `build_library_model` rebuilds the whole matching section
    on every call (task-3-review M-2, carried forward — task-4-review M-5),
    and a successful add/remove calls this twice (before and after
    dispatch). Acceptable for a click-rate surface; flagged here so the
    next reader does not assume otherwise."""
    section = kind
    try:
        # `limit=0` ("no cap" — see `LibraryQuery.limit`'s docstring) so a
        # section with more rows than one API page cannot hide the very row
        # this lookup is for; `section=` already narrows the scan to rows
        # that could possibly match `kind`.
        model = build_library_model(
            auth,
            # `only_key` narrows the model to THIS row: the sweeps for every
            # other section are skipped (they feed `counts`, which a
            # single-row lookup does not read), and only this row is
            # projected. Before it, `show`/`add`/`remove` enumerated the
            # caller's whole Library — including a store sweep that pages to
            # exhaustion — to answer about one id (Devin Review on #2529,
            # round 13).
            LibraryQuery(section=section, limit=0, only_key=f"{kind}:{item_id}"),
            conn,
        )
    except UnsupportedLibraryQueryError:
        raise _not_found() from None
    match = next((r for r in model["rows"] if r.wire["kind"] == kind and str(r.wire["id"]) == item_id), None)
    if match is None:
        raise _not_found()
    return match


class LibraryPageTab(BaseModel):
    key: str
    label: str
    count: int


class LibraryPageBandLink(BaseModel):
    href: str
    label: str


class LibraryRowPage(BaseModel):
    type_key: str = ""
    tab: str = ""
    type_label: str = ""
    glyph: str = ""
    origin: str = ""
    origin_label: str = ""
    added_iso: str | None = None
    owner_label: str = ""
    ownership: str = ""
    visibility: str = ""
    visibility_label: str = ""
    meta_text: str = ""
    shareable: bool = False
    share_type: str | None = None
    requirement: str = "optional"
    requirement_label: str = ""
    tags: list[str] = Field(default_factory=list)
    marketplace_key: str = ""
    marketplace_label: str = ""
    marketplace_builtin: bool = False
    trust_level: str = ""
    verified: bool = False
    publisher_kind: str = ""
    usage: dict[str, int] | None = None
    usage_text: str = ""
    stack_state: str = ""
    stack_pill: str = ""
    stack_action: str = ""
    stack_undo: str = ""
    stack_title: str = ""
    stack_locked: bool = False
    is_folder: bool = False
    file_count: int = 0
    children_hidden: int = 0
    slug: str = ""
    parent_id: str = ""
    file_id: str = ""
    file_name: str = ""
    file_kind: str = ""
    file_format: str = ""
    format_keys: list[str] = Field(default_factory=list)
    ingest_label: str = ""
    own_description: str = ""
    what_it_does: str = ""
    try_asking: str = ""
    skill_count: int | None = None
    status_label: str = ""
    entity_client: list[str] = Field(default_factory=list)
    entity_industry: list[str] = Field(default_factory=list)
    entity_offering: list[str] = Field(default_factory=list)
    entity_doctype: list[str] = Field(default_factory=list)
    match_terms: str = ""


class LibraryAgentRef(BaseModel):
    id: str
    name: str


class LibraryPageRow(BaseModel):
    key: str
    kind: str
    id: str
    backing: dict[str, str | None]
    name: str
    description: str = ""
    owner: dict[str, Any]
    sharing: dict[str, Any]
    access: dict[str, Any]
    detail_path: str
    connection: dict[str, Any] | None = None
    used_by: list[LibraryAgentRef] | None = Field(
        default=None,
        description="The caller's own agents that have this item attached, by name. Null for a kind an agent cannot be given.",
    )
    page: LibraryRowPage


class LibraryPageSection(BaseModel):
    key: str
    tab: str
    label: str
    hint: str = ""
    kind: str = ""
    glyph: str = ""
    band_link: LibraryPageBandLink | None = None
    count: int
    rows: list[LibraryPageRow]


class LibraryPageDefinitions(BaseModel):
    model_count: int = 0
    metric_count: int = 0
    glossary_count: int = 0
    glossary_count_label: str = ""
    browse_href: str = "/semantic-layer"


class LibraryPageEntityFacet(BaseModel):
    key: str
    label: str


class LibraryPageAddMenu(BaseModel):
    source: bool
    tools: bool
    package: bool
    apps: bool
    build: bool
    upload: bool
    agent: bool


class LibraryPageEmptyAction(BaseModel):
    href: str
    label: str
    admin_only: bool = False


class LibraryPageEmpty(BaseModel):
    title: str
    body: str
    body_admin: str
    actions: list[LibraryPageEmptyAction]


class LibraryPageDestination(BaseModel):
    key: str
    label: str
    h1: str
    add_label: str
    empty: LibraryPageEmpty | None
    received_items: int | None = None


class LibraryPageResponse(BaseModel):
    tabs: list[LibraryPageTab]
    counts: dict[str, int]
    sections: list[LibraryPageSection]
    definitions: LibraryPageDefinitions | None = None
    load_errors: list[str]
    grantable_exists: bool
    connected: bool
    show_unverified_trust: bool
    entity_facets: list[LibraryPageEntityFacet]
    knowledge_map: bool
    knowledge: bool = False
    add_menu: LibraryPageAddMenu
    narrowed: bool
    lede: str
    destination: LibraryPageDestination | None = None
    folder_peek: int
    is_admin: bool
    user_id: str


class LibraryFolderFile(BaseModel):
    id: str
    name: str
    detail_path: str
    page: LibraryRowPage


class LibraryFolderFilesResponse(BaseModel):
    collection_id: str
    slug: str
    files: list[LibraryFolderFile]
    total: int
    hidden: int


class LibraryFacetValue(BaseModel):
    value: str
    label: str
    count: int


class LibraryFacetResponse(BaseModel):
    values: list[LibraryFacetValue]


def _page_row(c: dict, used_by: Callable[[dict], list[dict] | None]) -> dict:
    return {**_build_wire(c), "used_by": used_by(c), "page": project_page_row(c)}


LibraryDestinationKey = Literal["data_packages", "memory", "marketplace"]


def _destination_payload(destination: Any, user: dict) -> dict:
    from app.web.browse_destinations import MEMORY

    received = None
    if destination.key == MEMORY.key:
        from app.api.memory_received import received_item_count

        try:
            received = received_item_count(user)
        except Exception:
            logger.exception("memory destination: the received-items count is unavailable")
    empty = (
        {
            "title": destination.empty_title,
            "body": destination.empty_body,
            "body_admin": destination.empty_body_admin,
            "actions": [dict(action) for action in destination.empty_actions],
        }
        if destination.empty_title
        else None
    )
    return {
        "key": destination.key,
        "label": destination.label,
        "h1": destination.h1,
        "add_label": destination.add_label.removeprefix("+ "),
        "empty": empty,
        "received_items": received,
    }


def _build_library_page(
    user: dict,
    request: Request,
    conn: duckdb.DuckDBPyConnection,
    named: LibraryDestinationKey | None = None,
) -> dict:
    from app.instance_config import (
        get_agent_profiles_enabled,
        get_knowledge_enabled,
        get_library_knowledge_map_enabled,
        get_named_browse_destinations_enabled,
    )
    from app.web.browse_destinations import DESTINATIONS, LIBRARY_NARROW

    knowledge = get_knowledge_enabled()
    if named is not None:
        if not get_named_browse_destinations_enabled() and not (knowledge and named == "memory"):
            raise HTTPException(status_code=404, detail="not_found")
        destination = DESTINATIONS[named]
    else:
        destination = LIBRARY_NARROW if get_named_browse_destinations_enabled() else None
    started = time.perf_counter()
    page = load_library_page(user, request, conn, destination)
    model_done = time.perf_counter()
    model = page.model
    agent_profiles_on = get_agent_profiles_enabled()
    used_by = agents_using(str(user.get("id") or ""), enabled=agent_profiles_on)
    usage_done = time.perf_counter()
    dropped_tabs: list[tuple[str, int]] = []
    sections = [
        {
            "key": sec["key"],
            "tab": sec["tab"],
            "label": sec["label"],
            "hint": sec.get("hint") or "",
            "kind": sec.get("kind") or "",
            "glyph": sec.get("glyph") or "",
            "band_link": sec.get("band_link"),
            "count": sec["count"],
            "rows": [_page_row(c, used_by) for c in sec["rows"]],
        }
        for sec in model["library_sections"]
        if not (knowledge and named is None and sec["key"] == "memory_domain")
    ]
    if knowledge and named is None:
        dropped_tabs = [
            (sec["tab"], sec["count"]) for sec in model["library_sections"] if sec["key"] == "memory_domain"
        ]
    tab_counts = {t["key"]: t["count"] for t in model["library_tabs"]}
    counts = dict(model["counts"])
    for tab, count in dropped_tabs:
        tab_counts[tab] = max(0, tab_counts.get(tab, 0) - count)
        if tab in counts:
            counts[tab] = max(0, counts[tab] - count)
    body = {
        "tabs": [{"key": t["key"], "label": t["label"], "count": tab_counts[t["key"]]} for t in model["library_tabs"]],
        "counts": {**counts, "in_stack": page.in_stack_count},
        "sections": sections,
        "definitions": (model["library_definitions"] or None)
        if (named is None and not knowledge) or (named is not None and destination.show_definitions)
        else None,
        "load_errors": list(model["load_errors"]),
        "grantable_exists": model["library_grantable_exists"],
        "connected": _has_connected_tools(user),
        "show_unverified_trust": show_unverified_trust(),
        "entity_facets": [{"key": key, "label": label} for _t, key, label in _entity_facet_spec()],
        "knowledge_map": get_library_knowledge_map_enabled(),
        "knowledge": knowledge,
        "add_menu": add_menu_flags(
            is_admin=page.auth.is_admin,
            destination=destination,
            data_apps_on=data_apps_nav_enabled(),
            agent_profiles_on=agent_profiles_on,
        ),
        "narrowed": destination is not None,
        "lede": destination.lede if destination is not None else DEFAULT_LEDE,
        "destination": _destination_payload(destination, user) if named is not None else None,
        "folder_peek": _LIBRARY_FOLDER_PEEK,
        "is_admin": page.auth.is_admin,
        "user_id": str(user.get("id") or ""),
    }
    if page.auth.is_admin:
        finished = time.perf_counter()
        request.state.library_server_timing = ", ".join(
            f"{name};dur={duration * 1000:.1f}"
            for name, duration in (
                ("model", model_done - started),
                ("agent_usage", usage_done - model_done),
                ("serialize", finished - usage_done),
                ("handler_total", finished - started),
            )
        )
    return body


@router.get("/page", response_model=LibraryPageResponse, dependencies=[Depends(request_memo_scope)])
async def get_library_page(
    request: Request,
    response: Response,
    destination: LibraryDestinationKey | None = Query(None),
    user: dict = Depends(require_session_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """The data the `/library` page renders, for the same caller and the same
    authorization context as the server-rendered page. Interactive session
    only: a personal access token is refused (403). `destination` narrows it
    to a named browse destination (`/data-packages`, `/memory`) and adds that
    page's heading, empty state and add label."""
    body = await run_in_threadpool(_build_library_page, user, request, conn, destination)
    if timing := getattr(request.state, "library_server_timing", None):
        response.headers["Server-Timing"] = timing
    return body


@router.get("/folders/{collection_id}/files", response_model=LibraryFolderFilesResponse)
def get_library_folder_files(
    collection_id: str,
    request: Request,
    q: str = "",
    limit: int | None = Query(None, ge=1),
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
    scope: ReadScope = Depends(get_read_scope),
):
    """Files of one collection as Library child rows: the peek when `q` is
    empty, the matching files when it is set. 404 for a missing collection and
    for one the caller cannot access, admins exempt."""
    from app.auth.access import require_collection_access
    from app.library_model import _AGENT_ADD_TOOLTIP, _AGENT_HAS, _AGENT_HAS_TOOLTIP
    from src.repositories import corpus_files_repo, file_corpora_repo

    col = file_corpora_repo().get(collection_id)
    if not col or not scope.can_read_corpus(col["id"]):
        raise HTTPException(status_code=404, detail="collection_not_found")
    try:
        require_collection_access("{collection_id}")(request, user, conn)
    except HTTPException as denied:
        if denied.status_code == 403:
            raise HTTPException(status_code=404, detail="collection_not_found") from None
        raise

    q_norm = (q or "").strip()
    if q_norm:
        size = min(limit or _LIBRARY_MATCH_LIMIT, _LIBRARY_MATCH_LIMIT)
    else:
        size = min(limit or _LIBRARY_FOLDER_PEEK, LIBRARY_MAX_PAGE_SIZE)
    repo = corpus_files_repo()
    files = repo.list_for_corpus(
        col["id"], limit=size, q=q_norm or None, order="newest" if q_norm else "oldest", scope=scope
    )
    total = repo.count_for_corpus(col["id"], q=q_norm or None, scope=scope)

    facts = _library_child_row_context(col, user["id"])
    rows = []
    for f in files:
        child = _library_child_row(
            f,
            col,
            origin=library_origin(col),
            owner_label=facts["owner_label"],
            ownership=facts["ownership"],
            owner_key="me" if facts["owned"] else (col.get("created_by") or ""),
            visibility=facts["visibility"](f["id"]),
            stack_state="in_stack" if facts["in_stack"] else "available",
            stack_title=_AGENT_HAS_TOOLTIP if facts["in_stack"] else _AGENT_ADD_TOOLTIP,
            stack_pill=_AGENT_HAS,
        )
        child["tab"] = "knowledge"
        rows.append(
            {
                "id": child["id"],
                "name": child["title"],
                "detail_path": child["href"],
                "page": project_page_row(child),
            }
        )
    return {
        "collection_id": col["id"],
        "slug": col.get("slug") or "",
        "files": rows,
        "total": total,
        "hidden": max(0, total - len(rows)),
    }


@router.get("/facets/{facet}", response_model=LibraryFacetResponse)
def get_library_facet_values(
    facet: str,
    q: str = "",
    limit: int = Query(50, ge=1, le=_LIBRARY_FACET_SEARCH_MAX),
    user: dict = Depends(get_current_user),
    scope: ReadScope = Depends(get_read_scope),
):
    """Typed JSON alias of the `/library/facets/{facet}` typeahead."""
    return facet_values(facts_repo_if_available(), facet, q, limit, scope)


@router.get("/{kind}/{item_id:path}")
def get_library_item(
    kind: str,
    item_id: str,
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """One Library row plus its kind's detail model and access block (spec
    §5.1 `show`).

    `item_id` uses the `:path` converter because a plugin's id is
    "<marketplace_id>/<plugin_name>" (a literal `/`) — every other kind's id
    has none, so the converter is a no-op for them.
    """
    auth = build_auth_context(user, request=request, conn=conn)
    match = _resolve_row(kind, item_id, auth, conn)
    return {
        # `detail` is `null` — never a 404 — when the kind's builder cannot
        # honour this caller's restricted principal (see
        # `build_library_detail`); the row and access block still answer in
        # full, from the caller's own scope.
        "row": serialize_library_row(match),
        "detail": {
            "file_id": item_id,
            "filename": match.wire["name"],
            "file_format": match.page["file_format"],
            "collection_id": match.page["standalone_collection_id"],
            "collection_slug": match.page["slug"],
        }
        if match.page.get("standalone_collection_id")
        else build_library_detail(kind, item_id, auth, conn),
        "access": match.wire["access"],
    }


def _refuse(reason: str) -> HTTPException:
    """The one refusal shape for an action a row's own `access.actions`
    does not offer (spec §5.2). `interactive_session_required` answers 403
    — it names a credential that structurally cannot perform this action,
    the same status every other "you need a different credential" refusal
    in this codebase uses (`app/auth/dependencies.py`'s surface checks,
    `_AGENT_PAT_ALLOWED_PREFIXES`'s 401 sibling for `/api/library` itself).
    Every other reason (`admin_only`, `required_by_admin`,
    `unsupported_kind`) is a business-rule refusal on an otherwise-usable
    credential, which is a 409 — the row exists and was read, but this verb
    does not apply to it right now."""
    status_code = 403 if reason == REASON_INTERACTIVE_SESSION_REQUIRED else 409
    return HTTPException(
        status_code,
        detail={
            "error": "unsupported_action",
            "reason": reason,
            "message": "This row does not offer that action. See `access.actions` in `agnes library show`.",
        },
    )


def _synthetic_request(path_params: dict) -> Request:
    """A real `starlette.requests.Request` over a minimal ASGI scope,
    carrying only `path_params` — used to invoke `require_resource_access`'s
    returned dependency in-process for a curated plugin (spec §5.2's
    dispatch binding: "re-authorize through the SAME guards", never a new
    RBAC decision) outside of FastAPI's own request/Depends cycle.

    A REAL `Request` rather than a duck-typed stand-in (task-4-review M-1):
    `require_resource_access`'s `dep` reads only `request.path_params`
    today, but a bare object carrying just that attribute turns any future
    read of `.state`/`.headers`/`.client` into an `AttributeError` — an
    unhandled 500 — with no warning at the call site that an off-ASGI
    caller exists. A real `Request` over an empty-but-valid scope answers
    those the same way an ASGI server would for a header-less, clientless
    request (`Headers({})`, `request.client is None`), degrading
    gracefully instead of crashing.
    """
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path_params": path_params,
            "headers": [],
            "query_string": b"",
        }
    )


def _dispatch_membership(
    kind: str, item_id: str, auth: AuthContext, conn: duckdb.DuckDBPyConnection, *, adding: bool
) -> None:
    """Perform the mutation `LIBRARY_DISPATCH[kind]` names, by calling the
    SAME in-process service function the specialist endpoint's own route
    handler calls — never a second, independent authorization decision and
    never an HTTP round-trip or a shell-out (task-4 brief).

    Only ever called after the caller's own `_access_block` already said
    this action is `available` for this row and this credential — the
    per-kind branches below still re-run the underlying route's own RBAC
    primitive (`can_access` / `require_resource_access`) rather than
    trusting that upstream computation, because it is the SAME guard, not a
    new one, and it is cheap next to the mutation itself.

    Defense in depth for the one case `_access_block` cannot rule out by
    construction: a caller whose principal is not a plain dict (an agent
    principal, or any other `PRINCIPAL_TYPES` member) reaches here
    despite that gate. Every downstream service function below takes a
    plain `user: dict` and unconditionally subscripts it (`user["id"]`) —
    calling one with a frozen dataclass raises a raw `TypeError`, which
    would otherwise surface as an unhandled `500` (ledger note, Task 2
    review: "store/marketplace mutation routes answer 500, not 403, for a
    frozen principal"). Checked here, once, so every kind gets the same
    typed `403 interactive_session_required` instead.
    """
    if not isinstance(auth.user, dict):
        raise _refuse(REASON_INTERACTIVE_SESSION_REQUIRED)
    user = auth.user

    if kind in ("data_package", "memory_domain"):
        from app.api.stack import subscribe_resource, unsubscribe_resource
        from app.resource_types import ResourceType

        rt = ResourceType(kind)
        if adding:
            subscribe_resource(user, rt, item_id)
        else:
            unsubscribe_resource(user, rt, item_id)
    elif kind == "files":
        from app.api.stack import add_artefact, remove_artefact

        if adding:
            add_artefact(user, item_id)
        else:
            remove_artefact(user, item_id)
    elif kind == "skill":
        from app.api.store import install_store_entity, uninstall_store_entity

        if adding:
            install_store_entity(item_id, user, conn)
        else:
            uninstall_store_entity(item_id, user, conn)
    elif kind == "plugin":
        marketplace_id, sep, plugin_name = item_id.partition("/")
        if sep:
            from app.api.marketplace import install_curated_plugin, uninstall_curated_plugin
            from app.auth.access import require_resource_access
            from app.resource_types import ResourceType

            # The SAME guard `curated_install`/`curated_uninstall` mount as a
            # `Depends` — invoked directly since this dispatch runs outside
            # FastAPI's own request cycle (see `_StaticPathParams`).
            guard = require_resource_access(ResourceType.MARKETPLACE_PLUGIN, "{marketplace_id}/{plugin_name}")
            guard(
                request=_synthetic_request({"marketplace_id": marketplace_id, "plugin_name": plugin_name}),
                user=user,
                conn=conn,
            )
            if adding:
                install_curated_plugin(marketplace_id, plugin_name, user)
            else:
                uninstall_curated_plugin(marketplace_id, plugin_name, user)
        else:
            # A store-published plugin (bare id, no `/`) — same origin split
            # `build_library_detail` uses for `show` (task-3-review C-1).
            from app.api.store import install_store_entity, uninstall_store_entity

            if adding:
                install_store_entity(item_id, user, conn)
            else:
                uninstall_store_entity(item_id, user, conn)
    elif kind == "recipe":
        # `LIBRARY_DISPATCH["recipe"]` names `/api/stack/subscribe` /
        # `/api/stack/subscription/{type}/{id}`, but every recipe row is
        # rendered via `_add_shared_row(..., droppable=False)`
        # unconditionally (`app/library_model.py`) — recipes are never
        # droppable under either membership mode, matching `app/api/
        # recipes.py`'s own module docstring ("Recipes aren't
        # stack-subscribable"). `add`/`remove` are therefore never
        # `available` on a recipe row, so this branch is unreachable
        # through the row-gated path above; kept explicit (task-4-review
        # M-2) rather than falling into the generic `else` so a reader
        # sees WHY, and so `ResourceType("recipe")` is never fed to
        # `app.api.stack`, whose own `_validate_type` would 400 it anyway
        # (only `DATA_PACKAGE`/`MEMORY_DOMAIN` are accepted there).
        raise _refuse(REASON_UNSUPPORTED_KIND)
    else:
        raise _refuse(REASON_UNSUPPORTED_KIND)


@router.post(
    "/{kind}/{item_id:path}/membership",
    responses={
        200: {
            "description": "Row was already a member — returned unchanged (idempotent)",
            "content": {"application/json": {"schema": {"type": "object"}}},
        },
        201: {
            "description": "Row added to the caller's default agent's stack",
            "content": {"application/json": {"schema": {"type": "object"}}},
        },
    },
)
def add_library_membership(
    kind: str,
    item_id: str,
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Add a Library row to the caller's default agent's stack (spec §5.2).

    Dispatches per `LIBRARY_DISPATCH` to the SAME service the specialist
    endpoint uses, then RE-READS the row and returns the authoritative
    result — never the request's own optimistic guess. `201` when this call
    actually changed membership; `200` when the row was already a member
    (idempotent, no change made).
    """
    auth = build_auth_context(user, request=request, conn=conn)
    row = _resolve_row(kind, item_id, auth, conn)
    add = row.wire["access"]["actions"]["add"]
    if not add["available"]:
        if add["reason"] == REASON_ALREADY_MEMBER:
            return {"row": serialize_library_row(row)}
        raise _refuse(add["reason"] or REASON_UNSUPPORTED_KIND)
    _dispatch_membership(kind, item_id, auth, conn, adding=True)
    from src.audit_helpers import log_safe

    log_safe(
        user_id=auth.account_id,
        action="library.membership_added",
        resource=f"{kind}:{item_id}",
        params={"kind": kind, "item_id": item_id},
        result="success",
    )
    updated = _resolve_row(kind, item_id, auth, conn)
    return JSONResponse(status_code=201, content={"row": serialize_library_row(updated)})


@router.delete("/{kind}/{item_id:path}/membership")
def remove_library_membership(
    kind: str,
    item_id: str,
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Remove a Library row from the caller's default agent's stack (spec
    §5.2) — the mirror of `add_library_membership`. `200` in every case:
    a row that was already not a member is returned unchanged (idempotent),
    same as a row this call actually removed membership from.
    """
    auth = build_auth_context(user, request=request, conn=conn)
    row = _resolve_row(kind, item_id, auth, conn)
    remove = row.wire["access"]["actions"]["remove"]
    if not remove["available"]:
        if remove["reason"] == REASON_NOT_MEMBER:
            return {"row": serialize_library_row(row)}
        raise _refuse(remove["reason"] or REASON_UNSUPPORTED_KIND)
    _dispatch_membership(kind, item_id, auth, conn, adding=False)
    from src.audit_helpers import log_safe

    log_safe(
        user_id=auth.account_id,
        action="library.membership_removed",
        resource=f"{kind}:{item_id}",
        params={"kind": kind, "item_id": item_id},
        result="success",
    )
    updated = _resolve_row(kind, item_id, auth, conn)
    return {"row": serialize_library_row(updated)}
