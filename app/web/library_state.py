import logging
import threading
import time
from typing import Any
from urllib.parse import quote, urlencode

import duckdb
from fastapi import HTTPException

from app.auth.access import is_unrestricted_admin, unrestricted_admin_reaches
from app.auth.super_admin import admin_reaches_item
from app.library_model import _human_size
from app.library_page import facts_repo_if_available
from app.web.nav_availability import artifacts_nav_enabled
from src.repositories import corpus_files_repo, file_corpora_repo, resource_grants_repo
from src.sharepoint_access.scope import ReadScope, read_scope_for_request

logger = logging.getLogger(__name__)


def refuse_restricted_principal(user: Any, detail: str) -> None:
    from app.auth.session_principal import PRINCIPAL_TYPES

    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(status_code=404, detail=detail)


def _manages(is_admin: bool, owner_id: str | None, user: dict, conn: duckdb.DuckDBPyConnection) -> bool:
    return owner_id == user["id"] or (is_admin and admin_reaches_item(owner_id, user["id"], conn))


def resolve_library_file(
    slug: str, file_id: str, user: dict, conn: duckdb.DuckDBPyConnection
) -> tuple[dict, dict, bool, bool]:
    from app.auth.access import can_user_access_collection
    from app.resource_types import ResourceType

    refuse_restricted_principal(user, "file_not_found")

    col = file_corpora_repo().get_by_slug(slug)
    if not col:
        raise HTTPException(status_code=404, detail="file_not_found")
    row = corpus_files_repo().get(file_id)
    if not row or row.get("corpus_id") != col["id"]:
        raise HTTPException(status_code=404, detail="file_not_found")

    is_admin = is_unrestricted_admin(user, conn)
    can_parent = unrestricted_admin_reaches(user, col.get("created_by"), conn) or can_user_access_collection(
        user, col["id"], conn
    )
    file_granted = False
    if not can_parent:
        try:
            file_granted = file_id in set(
                resource_grants_repo().list_resource_ids_for_user(user["id"], ResourceType.CORPUS_FILE.value)
            )
        except Exception:
            file_granted = False
    if not (can_parent or file_granted):
        raise HTTPException(status_code=404, detail="file_not_found")
    if not read_scope_for_request(user).sp_allows_file(file_id):
        raise HTTPException(status_code=404, detail="file_not_found")
    return col, row, is_admin, can_parent


def file_page_state(slug: str, file_id: str, user: dict, conn: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    from app.auth.access import can_user_edit_collection
    from app.resource_types import ResourceType
    from app.services.library_sharing import (
        current_share_group_ids,
        visibility_for,
        visibility_from_group_ids,
        visible_share_group_names,
    )
    from app.web.artifact_page_state import artifact_public_links_enabled

    col, row, is_admin, can_parent = resolve_library_file(slug, file_id, user, conn)
    url_scope = read_scope_for_request(user)
    if not can_parent:
        url_scope = url_scope.widened_by_file_grant(col["id"])

    size = row.get("size_bytes")
    from app.api.collections import source_managing_connection
    from src.source_links import source_urls_for_files

    managing = source_managing_connection(col["id"], fail_soft=True)
    managing_name = (managing.get("name") or managing.get("id")) if managing else None
    manages = _manages(is_admin, col.get("created_by"), user, conn)
    collection_grants = current_share_group_ids(ResourceType.COLLECTION.value, col["id"])
    return dict(
        is_admin=is_admin,
        collection=col,
        file=row,
        file_size_display=_human_size(size) if size else None,
        file_source_url=source_urls_for_files(url_scope, [file_id]).get(file_id),
        file_visibility=visibility_for(ResourceType.CORPUS_FILE.value, file_id),
        collection_visibility=visibility_from_group_ids(collection_grants),
        collection_shared_with=(
            visible_share_group_names(collection_grants, user["id"], can_share=manages) if can_parent else []
        ),
        via_collection=can_parent,
        collection_single=can_parent and corpus_files_repo().count_for_corpus(col["id"]) == 1,
        folder_root=(
            _folder_start(corpus_files_repo(), col["id"], url_scope)[0] if can_parent and row.get("path") else ""
        ),
        can_share=manages,
        can_manage=manages,
        can_edit=can_user_edit_collection(user, col["id"], conn),
        source_managed_by=managing_name,
        facts_lazy_url=(
            f"/library/{quote(col['slug'], safe='')}/f/{quote(file_id, safe='')}/facts"
            if facts_repo_if_available() is not None
            else None
        ),
        artifacts_enabled=artifacts_nav_enabled(),
        artifact_public_links=artifact_public_links_enabled(),
    )


def file_graph_state(
    col: dict, file_id: str, scope: ReadScope, *, is_admin: bool, can_parent: bool
) -> dict[str, Any] | None:
    from app.web.file_graph_view import build_view, extraction_status

    graph_repo_ = facts_repo_if_available()
    if graph_repo_ is None:
        return None
    try:
        summary = graph_repo_.file_graph_summary(scope, file_id, corpus_id=col["id"], via_file_grant=not can_parent)
    except Exception as e:
        logger.warning("/library/%s/f/%s/facts: file graph summary failed: %s", col.get("slug"), file_id, e)
        return None
    has_facts = (summary.get("total_nodes") or 0) + (summary.get("total_edges") or 0) > 0
    status = extraction_status(collection_id=col["id"], file_id=file_id, has_facts=has_facts, is_admin=is_admin)
    if status is None:
        return None
    return build_view(summary, status=status)


FACTS_SECTION_PAGE_SIZE = 20

FACTS_SUMMARY_CACHE_TTL_S = 30.0
facts_summary_cache_lock = threading.Lock()
facts_summary_cache: dict[tuple, tuple[float, dict]] = {}

facts_summary_inflight: dict[tuple, threading.Event] = {}
FACTS_SUMMARY_WAIT_S = 25.0


def cached_collection_facts_summary(
    facts_repo_, user: dict, scope: ReadScope, corpus_id: str, *, limit: int, offset: int
) -> dict:
    from src.rbac import _credential_surface

    if not scope.results_cacheable:
        return facts_repo_.collection_graph_summary(scope, corpus_id, limit=limit, offset=offset)
    version = getattr(facts_repo_, "corpus_graph_version", lambda _cid: 0)(corpus_id)
    key: tuple = (corpus_id, user.get("id") or "", _credential_surface(user), offset, version)
    if scope.sp_enforced or scope.source_anchors_exist:
        key = (*key, scope.cache_key)
    deadline = time.monotonic() + FACTS_SUMMARY_WAIT_S
    ours: threading.Event | None = None
    while True:
        now = time.monotonic()
        with facts_summary_cache_lock:
            cached = facts_summary_cache.get(key)
            if cached is not None and now - cached[0] < FACTS_SUMMARY_CACHE_TTL_S:
                return cached[1]
            leader = facts_summary_inflight.get(key)
            if leader is None:
                ours = threading.Event()
                facts_summary_inflight[key] = ours
                break
        if not leader.wait(timeout=max(0.0, deadline - time.monotonic())):
            break

    try:
        summary = facts_repo_.collection_graph_summary(scope, corpus_id, limit=limit, offset=offset)
    finally:
        if ours is not None:
            with facts_summary_cache_lock:
                facts_summary_inflight.pop(key, None)
            ours.set()

    now = time.monotonic()
    with facts_summary_cache_lock:
        facts_summary_cache[key] = (now, summary)
        expired = [k for k, (ts, _v) in facts_summary_cache.items() if now - ts >= FACTS_SUMMARY_CACHE_TTL_S]
        for k in expired:
            facts_summary_cache.pop(k, None)
    return summary


def reset_facts_summary_cache() -> None:
    with facts_summary_cache_lock:
        facts_summary_cache.clear()


FILES_SECTION_PAGE_SIZE = 25

CORPUS_FILE_STATUSES = ("indexed", "processing", "pending", "needs_review", "rejected")


def readable_collection_by_slug(
    slug: str, user: dict, conn: duckdb.DuckDBPyConnection, scope: ReadScope
) -> tuple[dict, bool]:
    from app.auth.access import can_user_access_collection

    refuse_restricted_principal(user, "collection_not_found")
    col = file_corpora_repo().get_by_slug(slug)
    if not col:
        raise HTTPException(status_code=404, detail="collection_not_found")
    is_admin = is_unrestricted_admin(user, conn)
    if (
        not unrestricted_admin_reaches(user, col.get("created_by"), conn)
        and not can_user_access_collection(user, col["id"], conn)
    ) or not scope.can_read_corpus(col["id"]):
        raise HTTPException(status_code=404, detail="collection_not_found")
    return col, is_admin


FOLDER_DESCENT_LIMIT = 8
SUBFOLDER_LIMIT = 500


def _folder_start(cf_repo, corpus_id: str, scope: ReadScope) -> tuple[str, list[dict[str, Any]]]:
    start = ""
    subs = cf_repo.subfolders(corpus_id, start, scope=scope)
    for _ in range(FOLDER_DESCENT_LIMIT):
        if len(subs) != 1 or cf_repo.count_for_corpus(corpus_id, scope=scope, folder=start):
            break
        start = subs[0]["path"]
        subs = cf_repo.subfolders(corpus_id, start, scope=scope)
    return start, subs


def collection_page_state(
    slug: str,
    user: dict,
    conn: duckdb.DuckDBPyConnection,
    scope: ReadScope,
    *,
    facts_page: int = 1,
    files_page: int = 1,
    q: str | None = None,
    status: str | None = None,
    folder: str | None = None,
) -> dict[str, Any]:
    from app.api.store import _resolve_owner_display
    from app.auth.access import can_user_edit_collection
    from app.resource_types import ResourceType
    from app.services.library_sharing import (
        current_share_group_ids,
        visibility_from_group_ids,
        visible_share_group_names,
    )

    col, is_admin = readable_collection_by_slug(slug, user, conn, scope)

    cf_repo = corpus_files_repo()
    q_norm = (q or "").strip() or None
    from app.api.collection_folder_reindex import folder_link_target, folder_reindex_panel

    folder_link = folder_link_target(col["id"], q_norm, user)
    if folder_link is not None and folder_link.path is not None:
        q_norm = folder_link.path
    status_norm = (status or "").strip() or None

    files_total_all = cf_repo.count_for_corpus(col["id"], scope=scope)
    files_indexed_total = cf_repo.count_for_corpus(col["id"], status="indexed", scope=scope) if files_total_all else 0
    single_file = None
    if files_total_all == 1:
        _rows = cf_repo.list_for_corpus(col["id"], limit=1, scope=scope)
        single_file = _rows[0] if _rows else None

    status_counts: dict[str, int] = {}
    if files_total_all:
        status_counts = {s: cf_repo.count_for_corpus(col["id"], status=s, scope=scope) for s in CORPUS_FILE_STATUSES}

    browsing = q_norm is None and status_norm is None and files_total_all > 0
    folder_root = ""
    folder_norm: str | None = None
    subfolders: list[dict[str, Any]] = []
    if browsing:
        folder_root, subfolders = _folder_start(cf_repo, col["id"], scope)
        folder_norm = (folder or "").strip("/") or folder_root
        if folder_norm != folder_root:
            subfolders = cf_repo.subfolders(col["id"], folder_norm, scope=scope)
        if len(subfolders) >= SUBFOLDER_LIMIT:
            subfolders = cf_repo.subfolders(col["id"], folder_norm, limit=SUBFOLDER_LIMIT + 1, scope=scope)
    subfolders_more = len(subfolders) > SUBFOLDER_LIMIT
    subfolders = subfolders[:SUBFOLDER_LIMIT]

    files_total = cf_repo.count_for_corpus(col["id"], q=q_norm, status=status_norm, scope=scope, folder=folder_norm)
    files_last_page = max(1, -(-files_total // FILES_SECTION_PAGE_SIZE)) if files_total else 1
    files_page_clamped = max(1, min(files_page, files_last_page))
    files = cf_repo.list_for_corpus(
        col["id"],
        limit=FILES_SECTION_PAGE_SIZE,
        offset=(files_page_clamped - 1) * FILES_SECTION_PAGE_SIZE,
        q=q_norm,
        status=status_norm,
        order="name" if browsing else "newest",
        scope=scope,
        folder=folder_norm,
    )

    owner_id = col.get("created_by")

    facts_page_clamped = max(1, facts_page)
    facts_lazy_url = None
    if facts_repo_if_available() is not None:
        _facts_qs = {"facts_page": facts_page_clamped, "files_page": files_page_clamped}
        if q_norm:
            _facts_qs["q"] = q_norm
        if status_norm:
            _facts_qs["status"] = status_norm
        facts_lazy_url = f"/library/{quote(slug, safe='')}/facts?{urlencode(_facts_qs)}"

    from app.api.collections import source_managing_connection
    from src.collection_sources import collection_source

    managing = source_managing_connection(col["id"], fail_soft=True)

    sharepoint_permissions_visible_to: list[str] | None = None
    if is_admin and managing is not None and managing.get("source_type") == "sharepoint":
        scope_row = next(
            (
                s
                for s in (managing.get("config") or {}).get("scopes") or []
                if isinstance(s, dict) and s.get("collection_id") == col["id"]
            ),
            None,
        )
        if scope_row is not None and scope_row.get("source_scope_id"):
            from src.repositories import use_pg

            if use_pg():
                from connectors.sharepoint.acl_sync import acl_snapshot_kind
                from src.repositories import sharepoint_state_repo

                try:
                    snap = sharepoint_state_repo().get(managing["id"], acl_snapshot_kind(scope_row["source_scope_id"]))
                except Exception as e:  # noqa: BLE001
                    logger.warning("/library/%s: ACL snapshot read failed: %s", slug, e)
                    snap = None
                if snap:
                    names = [p.get("display_name") for p in (snap.get("principals") or []) if p.get("display_name")]
                    if names:
                        sharepoint_permissions_visible_to = names

    pager_qs = {
        "q": q_norm,
        "status": status_norm,
        "files_page": files_page_clamped,
        "facts_page": facts_page_clamped,
    }

    manages = _manages(is_admin, owner_id, user, conn)
    collection_grants = current_share_group_ids(ResourceType.COLLECTION.value, col["id"])
    return dict(
        is_admin=is_admin,
        collection=col,
        folder_reindex=folder_reindex_panel(col["id"], q_norm, folder_link, scope),
        folder=folder_norm,
        folder_root=folder_root,
        subfolders=subfolders,
        subfolders_more=subfolders_more,
        folder_link_refused=folder_link is not None and folder_link.path is None,
        files=files,
        opens_as_file=files_total_all == 1 and cf_repo.count_for_corpus(col["id"]) == 1,
        files_total=files_total,
        files_total_all=files_total_all,
        files_indexed_total=files_indexed_total,
        files_page=files_page_clamped,
        files_page_size=FILES_SECTION_PAGE_SIZE,
        files_total_pages=files_last_page,
        single_file=single_file,
        files_q=q_norm or "",
        files_status=status_norm or "",
        files_status_counts=status_counts,
        pager_qs=pager_qs,
        owner_name=(_resolve_owner_display(owner_id) if owner_id else None),
        collection_visibility=visibility_from_group_ids(collection_grants),
        collection_shared_with=visible_share_group_names(collection_grants, user["id"], can_share=manages),
        can_share=manages,
        can_manage=manages,
        can_edit=can_user_edit_collection(user, col["id"], conn),
        facts_lazy_url=facts_lazy_url,
        source_managed_by=(managing.get("name") or managing.get("id")) if managing else None,
        collection_source=collection_source(col["id"], scope) if managing else None,
        sharepoint_permissions_visible_to=sharepoint_permissions_visible_to,
    )


def collection_facts_state(col: dict, user: dict, scope: ReadScope, facts_page: int) -> tuple[dict, int] | None:
    facts_repo_ = facts_repo_if_available()
    if facts_repo_ is None:
        return None
    facts_page_clamped = max(1, facts_page)
    try:
        summary = cached_collection_facts_summary(
            facts_repo_,
            user,
            scope,
            col["id"],
            limit=FACTS_SECTION_PAGE_SIZE,
            offset=(facts_page_clamped - 1) * FACTS_SECTION_PAGE_SIZE,
        )
        if summary["total"] <= 0:
            return None
        last_page = max(1, -(-summary["total"] // FACTS_SECTION_PAGE_SIZE))
        if facts_page_clamped > last_page:
            facts_page_clamped = last_page
            summary = cached_collection_facts_summary(
                facts_repo_,
                user,
                scope,
                col["id"],
                limit=FACTS_SECTION_PAGE_SIZE,
                offset=(facts_page_clamped - 1) * FACTS_SECTION_PAGE_SIZE,
            )
    except Exception as e:
        logger.warning("/library/%s/facts: facts summary failed: %s", col.get("slug"), e)
        return None
    return summary, facts_page_clamped
