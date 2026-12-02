from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

import duckdb
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.auth.dependencies import _get_db, get_current_user
from app.auth.read_scope import get_read_scope
from src.ingest.spreadsheet import XLSX_TYPING_NOTE_KEY
from src.sharepoint_access.scope import ReadScope

router = APIRouter(prefix="/api/library/collections", tags=["library"])

FileStatus = Literal["indexed", "processing", "pending", "needs_review", "rejected"]


class CollectionPageFile(BaseModel):
    id: str
    filename: str
    file_type: str
    size_bytes: int | None = None
    size_label: str
    processing_status: str
    typing_note: str | None = None
    reason: str | None = None
    bundle_children: int | None = None
    bundle_indexed: int | None = None
    from_archive: bool = False
    path: str | None = None
    path_segments: list[str] = []
    download_href: str | None = None
    created_at: datetime | None = None


class CollectionSubfolder(BaseModel):
    name: str
    path: str
    files: int
    updated_at: datetime | None = None


class CollectionStatusCount(BaseModel):
    status: FileStatus
    count: int


class CollectionFolderReindex(BaseModel):
    path: str
    up_to_date_as_of: datetime | None = None
    files_in_folder: int
    size_level: Literal["notice", "warning"] | None = None
    link: str | None = None
    active_job_id: str | None = None


class CollectionPageResponse(BaseModel):
    id: str
    slug: str
    name: str
    description: str | None = None
    created_at: datetime | None = None
    files_total_all: int
    files_indexed_total: int
    single_file: CollectionPageFile | None = None
    is_folder: bool = False
    opens_as_file: bool = False
    files: list[CollectionPageFile]
    files_total: int
    files_page: int
    files_page_size: int
    files_total_pages: int
    q: str
    status: str
    folder: str | None = None
    folder_root: str = ""
    subfolders: list[CollectionSubfolder] = []
    subfolders_more: bool = False
    status_counts: list[CollectionStatusCount]
    folder_link_refused: bool
    folder_reindex: CollectionFolderReindex | None = None
    owner_name: str | None = None
    visibility: str
    shared_with: list[str] = []
    can_share: bool
    can_manage: bool
    can_edit: bool
    is_admin: bool
    source_managed_by: str | None = None
    source_label: str | None = None
    sharepoint_visible_to: list[str] | None = None
    facts_available: bool


class CollectionFactConflictEntry(BaseModel):
    value: str
    document_name: str
    document_date: str | None = None


class CollectionFactConflict(BaseModel):
    key_label: str
    entries: list[CollectionFactConflictEntry]


class CollectionFact(BaseModel):
    type_label: str
    name: str
    claim_count: int
    quote_count: int
    revealed: bool
    conflicts: list[CollectionFactConflict]


class CollectionFactsSection(BaseModel):
    total: int
    page: int
    page_size: int
    total_pages: int
    type_counts: list[str]
    facts: list[CollectionFact]
    review_items: list[str]


class CollectionFactsResponse(BaseModel):
    section: CollectionFactsSection | None = None


def _file_out(collection: dict, f: dict) -> CollectionPageFile:
    from urllib.parse import quote

    from app.web.library_index import humanbytes

    status = f.get("processing_status") or "pending"
    detail = f.get("processing_detail") or {}
    reason = None
    if detail.get("reason") and status in ("rejected", "needs_review"):
        reason = str(detail["reason"])
    elif detail.get("note") and status in ("indexed", "pending"):
        reason = str(detail["note"])
    filename = f.get("filename") or ""
    path = f.get("path") or None
    segments = [s for s in (path or "").strip("/").split("/") if s]
    if segments and segments[-1] == filename:
        segments = segments[:-1]
    bundle = detail.get("kind") == "bundle"
    download = None
    if f.get("storage_path"):
        download = (
            f"/api/collections/{quote(str(collection['id']), safe='')}/files/"
            f"{quote(str(f['id']), safe='')}/raw?download=true"
        )
    return CollectionPageFile(
        id=str(f["id"]),
        filename=filename,
        file_type=f.get("file_type") or "",
        size_bytes=f.get("size_bytes"),
        size_label=humanbytes(f.get("size_bytes") or 0, 1),
        processing_status=status,
        reason=reason,
        typing_note=detail.get(XLSX_TYPING_NOTE_KEY),
        bundle_children=int(detail.get("children", 0)) if bundle else None,
        bundle_indexed=int(detail.get("indexed", 0)) if bundle else None,
        from_archive=bool(f.get("parent_file_id")) and not bundle,
        path=path,
        path_segments=segments,
        download_href=download,
        created_at=f.get("created_at"),
    )


def _page_out(state: dict[str, Any]) -> CollectionPageResponse:
    col = state["collection"]
    files = [_file_out(col, f) for f in state["files"]]
    single = state.get("single_file")
    panel = state.get("folder_reindex")
    source = state.get("collection_source") or {}
    return CollectionPageResponse(
        id=str(col["id"]),
        slug=col.get("slug") or "",
        name=col.get("name") or "",
        description=col.get("description") or None,
        created_at=col.get("created_at"),
        files_total_all=state["files_total_all"],
        files_indexed_total=state["files_indexed_total"],
        single_file=_file_out(col, single) if single else None,
        is_folder=state["is_folder"],
        opens_as_file=bool(state.get("opens_as_file")),
        files=files,
        files_total=state["files_total"],
        files_page=state["files_page"],
        files_page_size=state["files_page_size"],
        files_total_pages=state["files_total_pages"],
        q=state["files_q"],
        status=state["files_status"],
        folder=state.get("folder"),
        folder_root=state.get("folder_root") or "",
        subfolders=[CollectionSubfolder(**f) for f in state.get("subfolders") or []],
        subfolders_more=bool(state.get("subfolders_more")),
        status_counts=[CollectionStatusCount(status=s, count=n) for s, n in state["files_status_counts"].items()],
        folder_link_refused=state["folder_link_refused"],
        folder_reindex=(
            CollectionFolderReindex(
                path=panel.path,
                up_to_date_as_of=panel.up_to_date_as_of,
                files_in_folder=panel.files_in_folder,
                size_level=panel.size_level,
                link=panel.link,
                active_job_id=panel.active_job_id,
            )
            if panel
            else None
        ),
        owner_name=state.get("owner_name"),
        visibility=state["collection_visibility"],
        shared_with=state.get("collection_shared_with", []),
        can_share=bool(state["can_share"]),
        can_manage=bool(state["can_manage"]),
        can_edit=bool(state["can_edit"]),
        is_admin=bool(state["is_admin"]),
        source_managed_by=state.get("source_managed_by"),
        source_label=source.get("label"),
        sharepoint_visible_to=state.get("sharepoint_permissions_visible_to"),
        facts_available=state.get("facts_lazy_url") is not None,
    )


def _facts_out(summary: dict, page: int, page_size: int) -> CollectionFactsSection:
    from app.web.file_graph_view import humanize_key, humanize_slug, plural_label

    def review_text(item: dict) -> str:
        if item.get("kind") == "single_valued_conflict":
            dsts = item.get("dsts") or []
            names = ", ".join(humanize_slug(d.get("display_name")) for d in dsts)
            key = humanize_key(item.get("type") or "").lower()
            subject = humanize_slug(item["src"].get("display_name"))
            return f"{subject} has {len(dsts)} conflicting " + '"' + key + '" values: ' + names
        return f"{humanize_slug(item['a'].get('display_name'))} ↔ {humanize_slug(item['b'].get('display_name'))}"

    total = int(summary["total"])
    return CollectionFactsSection(
        total=total,
        page=page,
        page_size=page_size,
        total_pages=((total - 1) // page_size) + 1,
        type_counts=[f"{n} {plural_label(t, n)}" for t, n in (summary.get("type_counts") or {}).items()],
        facts=[
            CollectionFact(
                type_label=plural_label(f.get("type") or "", 1),
                name=humanize_slug(f.get("display_name"), f.get("type")),
                claim_count=int(f.get("claim_count") or 0),
                quote_count=int(f.get("quote_count") or 0),
                revealed=bool(f.get("revealed")),
                conflicts=[
                    CollectionFactConflict(
                        key_label=humanize_key(c.get("key") or ""),
                        entries=[
                            CollectionFactConflictEntry(
                                value=str(e.get("value")),
                                document_name=str(e.get("document_name") or ""),
                                document_date=str(e["document_date"]) if e.get("document_date") else None,
                            )
                            for e in c.get("entries") or []
                        ],
                    )
                    for c in f.get("conflicts") or []
                ],
            )
            for f in summary.get("facts") or []
        ],
        review_items=[review_text(item) for item in summary.get("review_items") or []],
    )


@router.get("/{slug}", response_model=CollectionPageResponse)
def get_collection_page(
    slug: str,
    files_page: int = Query(1),
    q: str | None = None,
    status: str | None = None,
    folder: str | None = None,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
    scope: ReadScope = Depends(get_read_scope),
):
    """What the collection page shows to this caller: its files (searched by name
    or folder with `q`, narrowed by processing `status`, paged by `files_page`),
    the counts, sharing, what the caller may change and the folder reindex panel.
    Without `q` and `status` the files are browsed by folder: `folder` (default:
    where browsing starts, `folder_root`) lists its own files and `subfolders`.
    404 for a missing collection and for one the caller cannot open."""
    from app.web.library_state import collection_page_state

    return _page_out(
        collection_page_state(slug, user, conn, scope, files_page=files_page, q=q, status=status, folder=folder)
    )


@router.get("/{slug}/facts", response_model=CollectionFactsResponse)
def get_collection_facts(
    slug: str,
    facts_page: int = Query(1),
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
    scope: ReadScope = Depends(get_read_scope),
):
    """The Facts section of the collection page: the caller's readable facts
    evidenced by this collection, paged by `facts_page`, with their conflicts
    and review items. `section` is null when the knowledge graph is off, the
    backend has none, or the caller can read no facts here."""
    from app.web.library_state import FACTS_SECTION_PAGE_SIZE, collection_facts_state, readable_collection_by_slug

    col, _is_admin = readable_collection_by_slug(slug, user, conn, scope)
    facts = collection_facts_state(col, user, scope, facts_page)
    if facts is None:
        return CollectionFactsResponse()
    summary, page = facts
    return CollectionFactsResponse(section=_facts_out(summary, page, FACTS_SECTION_PAGE_SIZE))
