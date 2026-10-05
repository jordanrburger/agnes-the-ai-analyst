"""Library over REST — the same model the /library page renders.

Spec: docs/superpowers/specs/2026-09-15-desktop-web-ia-parity-design.md §5.1.
The serializer below is the ONE place that decides what leaves the server
(spec §2.3): `build_library_model` already splits every row into a
`LibraryRowModel(wire, page)` pair (`app/library_model.py`, Task 1) — `wire`
holds exactly the ten spec fields and `page` the template-only vocabulary
(search blobs, stack endpoints, facet keys) that `library.html` needs and a
PAT/CLI caller must never see. Emitting `row.wire` verbatim, rather than
re-projecting the row from scratch, is what keeps this an allowlist by
construction: a new template-only field on `page` cannot leak here merely
by existing, because nothing here reads `page` at all.
"""

from __future__ import annotations

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from app.auth.dependencies import _get_db, get_current_user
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
    build_library_model,
    decode_library_cursor,
)

router = APIRouter(prefix="/api/library", tags=["library"])

#: The detail builder per wire kind (`app.library_model.LIBRARY_DISPATCH`'s
#: own key vocabulary — `"agent_template"`, never the row's internal
#: `type_key` spelling `"agent"`). Each target is `module:function`, resolved
#: lazily (`build_library_detail`) so importing this module never pulls in
#: every other API module's dependency graph up front. Every target is an
#: EXISTING kind-owning module's own detail builder, extracted from its
#: route handler where the route was the only caller — never a second,
#: independent query over the same row (task-3 brief).
#:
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
    "agent_template": "app.api.store:entity_detail_payload",
    "data_package": "app.api.stack_views:package_detail_payload",
    "memory_domain": "app.api.stack_views:domain_detail_payload",
    "data_app": "app.api.data_apps:app_detail_payload",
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

#: Kinds whose builder DOES take `(item_id, user, conn)` and is written to
#: handle a restricted principal itself, fail-closed — so they are exempt
#: from the "withhold detail from an `AgentPrincipal`" rule below rather
#: than losing their detail model. Today: `memory_domain`, whose payload
#: filters items with `app.api.memory._can_view_item` (Devin Review on
#: #2529, round 9) and treats a principal with no contributor identity as
#: entitled to non-personal items only.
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
async def get_library(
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


#: `LibraryQuery.section` speaks the Library's internal `type_key`
#: vocabulary (`app.library_model._SECTION_ORDER`), not the spec's wire
#: `kind` — the two disagree for exactly one entry: an agent template's
#: `type_key` is the ambiguous `"agent"`, overridden to the wire kind
#: `"agent_template"` (`app.library_model._WIRE_KIND_OVERRIDES`). Reversed
#: here so `GET /api/library/agent_template/{id}` can filter
#: `build_library_model` down to the one section that can possibly hold it,
#: same as every other kind does by passing its own name straight through.
_SECTION_FOR_WIRE_KIND = {"agent_template": "agent"}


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
    section = _SECTION_FOR_WIRE_KIND.get(kind, kind)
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
            # The row's `key` is `"<WIRE kind>:<id>"` — the same vocabulary
            # this route speaks, not the internal section key (they differ
            # for exactly one kind: `agent_template` sits in section
            # `agent`).
            LibraryQuery(section=section, limit=0, only_key=f"{kind}:{item_id}"),
            conn,
        )
    except UnsupportedLibraryQueryError:
        raise _not_found() from None
    match = next((r for r in model["rows"] if r.wire["kind"] == kind and str(r.wire["id"]) == item_id), None)
    if match is None:
        raise _not_found()
    return match


@router.get("/{kind}/{item_id:path}")
async def get_library_item(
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
        "detail": build_library_detail(kind, item_id, auth, conn),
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
    construction: a caller whose principal is not a plain dict (a co-session
    `SessionPrincipal`, or any future `PRINCIPAL_TYPES` member) reaches here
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
    elif kind in ("skill", "agent_template"):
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
async def add_library_membership(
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
async def remove_library_membership(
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
