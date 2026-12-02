from __future__ import annotations

from datetime import datetime
from typing import Any
from urllib.parse import quote

import duckdb
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.auth.dependencies import _get_db, get_current_user
from app.auth.read_scope import get_read_scope
from src.ingest.spreadsheet import XLSX_TYPING_NOTE_KEY
from src.sharepoint_access.scope import ReadScope

router = APIRouter(prefix="/api/library/collections", tags=["library"])

PUBLISHABLE_TYPES = ("html", "htm", "md", "markdown")


class CollectionFileTable(BaseModel):
    id: str = Field(description="The table's id in the catalog.")
    query_name: str = Field(description="The name a query reads the table by, the one to write in SQL.")


class CollectionFilePageResponse(BaseModel):
    collection_id: str
    collection_slug: str
    collection_name: str
    id: str
    filename: str
    file_type: str
    size_label: str | None = None
    created_at: datetime | None = None
    processing_status: str
    typing_note: str | None = None
    reingest_will_not_help: bool
    download_href: str | None = None
    download_label: str
    source_url: str | None = None
    visibility: str
    collection_visibility: str
    collection_shared_with: list[str] = []
    via_collection: bool
    collection_single: bool
    collection_description: str | None = None
    folder_segments: list[str] = []
    folder_root: str = ""
    can_share: bool
    can_manage: bool
    can_reingest: bool
    can_delete: bool
    publishable: bool
    public_links: bool
    graph_available: bool
    tables: list[CollectionFileTable] = Field(
        default_factory=list,
        description="The tables this file became that the caller may query, in the order they were loaded. "
        "Empty for a file that is not a table.",
    )


class FileGraphQuote(BaseModel):
    quote: str


class FileGraphDocument(BaseModel):
    name: str | None = None
    date: str | None = None
    url: str | None = None


class FileGraphElsewhere(BaseModel):
    value: str
    documents: list[FileGraphDocument]


class FileGraphAttr(BaseModel):
    label: str
    value: str
    differs_elsewhere: bool
    elsewhere: list[FileGraphElsewhere]


class FileGraphNode(BaseModel):
    id: str
    title: str
    attrs: list[FileGraphAttr]
    disagreements: list[FileGraphAttr]
    quotes: list[FileGraphQuote]
    revealed: bool


class FileGraphGroup(BaseModel):
    type: str
    label: str
    count: int
    rows: list[FileGraphNode]
    more: list[FileGraphNode]
    more_label: str


class FileGraphEdge(BaseModel):
    id: str
    src: str
    label: str
    dst: str
    quotes: list[FileGraphQuote]


class FileGraphStatus(BaseModel):
    state: str
    message: str | None = None
    at: str | None = None
    detail: str | None = None


class FileGraphCard(BaseModel):
    status: FileGraphStatus
    total_nodes: int
    total_edges: int
    groups: list[FileGraphGroup]
    edges: list[FileGraphEdge]
    limit_applied: bool
    shown_nodes: int
    shown_edges: int


class FileGraphResponse(BaseModel):
    card: FileGraphCard | None = None


def _quotes(raw: Any) -> list[FileGraphQuote]:
    return [FileGraphQuote(quote=str(q.get("quote") or "")) for q in raw or [] if isinstance(q, dict)]


def _attr(a: dict) -> FileGraphAttr:
    return FileGraphAttr(
        label=a["label"],
        value=a["value"],
        differs_elsewhere=a["differs_elsewhere"],
        elsewhere=[
            FileGraphElsewhere(value=o["value"], documents=[FileGraphDocument(**d) for d in o["documents"]])
            for o in a["elsewhere"]
        ],
    )


def _node(n: dict) -> FileGraphNode:
    return FileGraphNode(
        id=str(n["id"]),
        title=n["title"],
        attrs=[_attr(a) for a in n["attrs"]],
        disagreements=[_attr(a) for a in n["disagreements"]],
        quotes=_quotes(n["quotes"]),
        revealed=n["revealed"],
    )


def _card(view: dict) -> FileGraphCard:
    return FileGraphCard(
        status=FileGraphStatus(**{k: view["status"].get(k) for k in ("state", "message", "at", "detail")}),
        total_nodes=view["total_nodes"],
        total_edges=view["total_edges"],
        groups=[
            FileGraphGroup(
                type=g["type"],
                label=g["label"],
                count=g["count"],
                rows=[_node(n) for n in g["rows"]],
                more=[_node(n) for n in g["more"]],
                more_label=g["more_label"],
            )
            for g in view["groups"]
        ],
        edges=[
            FileGraphEdge(id=str(e["id"]), src=e["src"], label=e["label"], dst=e["dst"], quotes=_quotes(e["quotes"]))
            for e in view["edges"]
        ],
        limit_applied=view["limit_applied"],
        shown_nodes=view["shown_nodes"],
        shown_edges=view["shown_edges"],
    )


def _file_tables(row: dict, user: dict, conn: duckdb.DuckDBPyConnection) -> list[CollectionFileTable]:
    from src.rbac import can_access_table
    from src.registry_view_name import view_name_for_registry_row
    from src.repositories import table_registry_repo

    detail = row.get("processing_detail") or {}
    ids = [str(i) for i in detail.get("derived_table_ids") or [] if isinstance(i, str) and i]
    if not ids:
        return []
    registry = table_registry_repo()
    tables = []
    for table_id in dict.fromkeys(ids):
        entry = registry.get(table_id)
        if entry is None or not can_access_table(user, table_id, conn):
            continue
        tables.append(CollectionFileTable(id=table_id, query_name=view_name_for_registry_row(entry)))
    return tables


def _folder_segments(row: dict) -> list[str]:
    segments = [s for s in (row.get("path") or "").strip("/").split("/") if s]
    return segments[:-1]


@router.get("/{slug}/files/{file_id}", response_model=CollectionFilePageResponse)
def get_collection_file_page(
    slug: str,
    file_id: str,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """What the file page shows to this caller: the file, its indexing state,
    its own sharing, where it lives at the source and what the caller may do
    with it. 404 for a missing file and for one the caller cannot open, through
    its collection or through its own share."""
    from app.web.library_state import file_page_state

    state = file_page_state(slug, file_id, user, conn)
    col, row = state["collection"], state["file"]
    detail = row.get("processing_detail") or {}
    download = None
    if row.get("storage_path"):
        download = (
            f"/api/collections/{quote(str(col['id']), safe='')}/files/{quote(str(row['id']), safe='')}"
            "/raw?download=true"
        )
    return CollectionFilePageResponse(
        collection_id=str(col["id"]),
        collection_slug=col.get("slug") or "",
        collection_name=col.get("name") or col.get("slug") or "",
        id=str(row["id"]),
        filename=row.get("filename") or "",
        file_type=row.get("file_type") or "",
        size_label=state.get("file_size_display"),
        created_at=row.get("created_at"),
        processing_status=row.get("processing_status") or "pending",
        typing_note=detail.get(XLSX_TYPING_NOTE_KEY),
        reingest_will_not_help=bool(detail.get("reingest_will_not_help")),
        download_href=download,
        download_label="Download Markdown copy" if row.get("sp_origin") == "sharepoint" else "Download",
        source_url=state.get("file_source_url"),
        visibility=state["file_visibility"],
        collection_visibility=state["collection_visibility"],
        collection_shared_with=state.get("collection_shared_with", []),
        via_collection=bool(state["via_collection"]),
        collection_single=bool(state["collection_single"]),
        collection_description=col.get("description") or None,
        folder_segments=_folder_segments(row),
        folder_root=state.get("folder_root") or "",
        can_share=bool(state["can_share"]),
        can_manage=bool(state["can_manage"]),
        can_reingest=bool(state["can_edit"]),
        can_delete=bool(state["can_edit"]) and not state.get("source_managed_by"),
        publishable=bool(state["artifacts_enabled"]) and (row.get("file_type") or "").lower() in PUBLISHABLE_TYPES,
        public_links=state.get("artifact_public_links") is not False,
        graph_available=state.get("facts_lazy_url") is not None,
        tables=_file_tables(row, user, conn),
    )


@router.get("/{slug}/files/{file_id}/graph", response_model=FileGraphResponse)
def get_collection_file_graph(
    slug: str,
    file_id: str,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
    scope: ReadScope = Depends(get_read_scope),
):
    """The file page's Knowledge graph card: what the graph learned from this
    file, grouped by type, with its relationships and quotes, or why it has
    nothing yet. `card` is null when the graph is off or never looks at this
    file."""
    from app.web.library_state import file_graph_state, resolve_library_file

    col, _row, is_admin, can_parent = resolve_library_file(slug, file_id, user, conn)
    view = file_graph_state(col, file_id, scope, is_admin=is_admin, can_parent=can_parent)
    return FileGraphResponse(card=_card(view) if view else None)
