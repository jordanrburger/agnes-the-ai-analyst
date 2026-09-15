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
from app.library_model import (
    LIBRARY_DEFAULT_PAGE_SIZE,
    LIBRARY_MAX_PAGE_SIZE,
    LibraryQuery,
    LibraryRowModel,
    UnsupportedLibraryQueryError,
    build_library_model,
)

router = APIRouter(prefix="/api/library", tags=["library"])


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
    browse path, not a missing key."""
    return {
        "semantic_models": definitions.get("model_count", 0),
        "metrics": definitions.get("metric_count", 0),
        "glossary_terms": definitions.get("glossary_count", 0),
        "browse_path": definitions.get("browse_href", "/semantic-layer"),
    }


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
    limit: int = Query(LIBRARY_DEFAULT_PAGE_SIZE, ge=1, le=LIBRARY_MAX_PAGE_SIZE),
    cursor: str | None = Query(None),
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """The caller's Library — the same rows `/library` renders, for the same
    authorization context (spec §2.3, §5.1)."""
    try:
        decode_cursor(cursor)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail={"error": "invalid_cursor", "message": "Cursor not recognized. Re-run without --cursor."},
        ) from None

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

    from app.instance_config import get_instance_id

    return serialize_library_model(model, auth, instance_id=get_instance_id())
