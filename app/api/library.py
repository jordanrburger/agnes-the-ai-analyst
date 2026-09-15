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

from app.auth.dependencies import _get_db, get_current_user
from app.auth_context import AuthContext, build_auth_context
from app.cursor import decode_cursor
from app.instance_config import get_instance_id
from app.library_model import (
    LIBRARY_DEFAULT_PAGE_SIZE,
    LIBRARY_MAX_PAGE_SIZE,
    LibraryQuery,
    LibraryRowModel,
    UnsupportedLibraryQueryError,
    build_library_model,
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
_DETAIL_BUILDERS: dict[str, str] = {
    "plugin": "app.api.marketplace:curated_detail_payload",
    "skill": "app.api.store:entity_detail_payload",
    "agent_template": "app.api.store:entity_detail_payload",
    "data_package": "app.api.data_packages:package_detail_payload",
    "memory_domain": "app.api.memory_domains:domain_detail_payload",
    "data_app": "app.api.data_apps:app_detail_payload",
    "recipe": "app.api.recipes:recipe_detail_payload",
    "files": "app.api.collections:collection_detail_payload",
}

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
    # over-ceiling case is checked below instead, alongside every other
    # query-shape error, so it always answers the same typed
    # `400 invalid_query` the CLI already renders.
    limit: int = Query(LIBRARY_DEFAULT_PAGE_SIZE, ge=1),
    cursor: str | None = Query(None),
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """The caller's Library — the same rows `/library` renders, for the same
    authorization context (spec §2.3, §5.1).

    The response envelope is `{generated_for, definitions, counts, tabs,
    next_cursor, load_errors}`. `load_errors` is additive over the spec's
    original shape (ruling, fix round 1): a list of `{"section": str,
    "error": str}` naming a backing service that failed to enumerate —
    empty in the normal case. A non-empty list means the rest of the
    response is genuinely partial (some section may be short), not wrong;
    `agnes library list` prints one warning line per entry.
    """
    try:
        decode_cursor(cursor)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail={"error": "invalid_cursor", "message": "Cursor not recognized. Re-run without --cursor."},
        ) from None
    if limit > LIBRARY_MAX_PAGE_SIZE:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "invalid_query",
                "message": f"limit must be between 1 and {LIBRARY_MAX_PAGE_SIZE}",
            },
        )

    auth = build_auth_context(user, request=request, conn=conn)
    try:
        model = build_library_model(
            auth,
            LibraryQuery(
                tab=tab,
                section=section,
                query=q,
                filters=tuple(filter_),
                sort=sort,
                in_stack=in_stack,
                limit=limit,
                cursor=cursor,
            ),
            conn,
        )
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


def build_library_detail(kind: str, item_id: str, auth: AuthContext, conn: duckdb.DuckDBPyConnection) -> dict:
    """The kind's detail model — the same fields the web detail hero renders
    for that kind (spec §3.3): a plugin's version/tagline/use cases/inner
    skills-agents-commands-MCP servers, a data package's tables and sync
    state, a hosted app's state and URL, and so on per `_DETAIL_BUILDERS`.

    Resolved through each kind's OWN existing detail builder rather than a
    new query per kind — `GET /api/marketplace/curated/...`, `GET /api/
    store/entities/{id}`, etc. already answer this for their kind, extracted
    into a plain function so this and the original route share one
    implementation instead of two readers of the same row drifting apart.

    Raises the shared `_not_found()` for an unsupported kind or a kind whose
    builder returns ``None`` (the id doesn't exist, or exists but this
    builder's own — redundant, since the caller already matched a visible
    Library row — visibility check declines it).
    """
    target = _DETAIL_BUILDERS.get(kind)
    if target is None:
        raise _not_found()
    module_path, _, func_name = target.partition(":")
    import importlib

    builder = getattr(importlib.import_module(module_path), func_name)
    if kind == "plugin":
        # The plugin row's `id` is the canonical "<marketplace_id>/
        # <plugin_name>" path (`app/services/library_grants.py::
        # granted_plugins`) — the same key `LIBRARY_DISPATCH`'s add/remove
        # path templates and `require_resource_access(MARKETPLACE_PLUGIN,
        # "{marketplace_id}/{plugin_name}")` use — so it is the one kind
        # whose detail builder takes two path segments, not one.
        marketplace_id, _, plugin_name = item_id.partition("/")
        detail = builder(marketplace_id, plugin_name, auth.user, conn)
    else:
        detail = builder(item_id, auth.user, conn)
    if detail is None:
        raise _not_found()
    if hasattr(detail, "model_dump"):
        return detail.model_dump()
    return dict(detail)


#: `LibraryQuery.section` speaks the Library's internal `type_key`
#: vocabulary (`app.library_model._SECTION_ORDER`), not the spec's wire
#: `kind` — the two disagree for exactly one entry: an agent template's
#: `type_key` is the ambiguous `"agent"`, overridden to the wire kind
#: `"agent_template"` (`app.library_model._WIRE_KIND_OVERRIDES`). Reversed
#: here so `GET /api/library/agent_template/{id}` can filter
#: `build_library_model` down to the one section that can possibly hold it,
#: same as every other kind does by passing its own name straight through.
_SECTION_FOR_WIRE_KIND = {"agent_template": "agent"}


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
    section = _SECTION_FOR_WIRE_KIND.get(kind, kind)
    try:
        # `limit=0` ("no cap" — see `LibraryQuery.limit`'s docstring) so a
        # section with more rows than one API page cannot hide the very row
        # this lookup is for; `section=` already narrows the scan to rows
        # that could possibly match `kind`.
        model = build_library_model(auth, LibraryQuery(section=section, limit=0), conn)
    except UnsupportedLibraryQueryError:
        raise _not_found() from None
    match = next((r for r in model["rows"] if r.wire["kind"] == kind and str(r.wire["id"]) == item_id), None)
    if match is None:
        raise _not_found()
    return {
        "row": serialize_library_row(match),
        "detail": build_library_detail(kind, item_id, auth, conn),
        "access": match.wire["access"],
    }
