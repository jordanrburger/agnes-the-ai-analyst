"""Collections API — file corpus CRUD + multipart upload (Slice 2).

Endpoints:

  POST   /api/collections                         auth (owned by creator)
  GET    /api/collections                         auth (RBAC-filtered list)
  GET    /api/collections/{collection_id}         require_collection_access("{collection_id}")
  DELETE /api/collections/{collection_id}         owner or admin
  GET    /api/collections/{collection_id}/files   require_collection_access("{collection_id}")
  GET    /api/collections/{collection_id}/files/{file_id}/preview
                                                  collection access OR corpus_file grant
  GET    /api/collections/{collection_id}/files/{file_id}/raw
                                                  collection access OR corpus_file grant

Fail-closed: the GET list returns only collections the caller can access
(granted + owned).

The two **preview** endpoints widen the read rule by one case — a grant on the
``corpus_file`` itself also grants them — because a file shared out of a folder
has to be viewable by the person it was shared with, who holds no grant on the
parent collection.

For a SharePoint ACL-mirroring **tiered** collection (``src.audience_classes``),
reachability above is unchanged, but document TEXT (raw bytes, the text
preview, and this file's chunk-backed search snippets) is narrowed further by
``_document_text_visible`` to callers holding the scope's top audience class
(or an admin) — a fail-toward-redacted stand-in for per-audience document
derivations (spec §4.4, §8.4, §9) until those exist. Non-tiered collections are
unaffected.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import re
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import partial
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal

import sqlalchemy as sa
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from app.api.artifacts_models import ArtifactOut
from app.auth.access import (
    can_user_access_collection,
    can_user_edit_collection,
    collection_edit_refusal,
    require_collection_edit,
    unrestricted_admin_reaches,
)
from app.auth.dependencies import get_current_user
from app.auth.read_scope import get_read_scope, require_collection_read
from app.auth.session_principal import ChannelPrincipal
from app.cursor import MAX_OFFSET
from app.services.journey import mark_journey
from src.audit_helpers import log_safe
from src.collection_kinds import FOLDER_ORIGIN
from src.collection_sources import collection_source, collection_sources, connections_for_collection
from src.corpus_allowlist import classify
from src.db_pg import after_commit
from src.file_storage import delete_corpus_file, store_corpus_bytes, store_corpus_file
from src.ingest.member_identity import is_reserved_member_stable_id
from src.ingest.tabular import file_id_suffix
from src.plain_text import has_visible_character
from src.registry_view_name import collection_label, renamed_upload_description
from src.repositories import (
    corpus_chunks_repo,
    corpus_file_events_repo,
    corpus_file_sources_repo,
    corpus_files_repo,
    file_corpora_repo,
    table_registry_repo,
)
from src.sharepoint_access import turn_marks
from src.sharepoint_access.scope import ReadScope, read_scope_for_management, read_scope_for_request
from src.source_links import source_urls_for_files

#: What this module is, to `resource_grants.source` (src/grant_sources.py).
GRANT_SOURCE = "collection_create"

logger = logging.getLogger(__name__)
_corpus_file_write_lock = threading.Lock()

router = APIRouter(prefix="/api/collections", tags=["collections"])

# Crash-stuck 'processing' rows must stay recoverable: BackgroundTasks aren't
# durable, so a server crash mid-ingest leaves a corpus_files row parked at
# 'processing' forever. A naive 409 guard on that status would then
# permanently block reingest — the very tool meant to recover it. Past this
# many minutes since the row's last update, 'processing' is treated as stale
# (crash-abandoned) rather than a live in-flight run. Tune upward if Part B's
# long-running ingests routinely exceed this window.
REINGEST_STALE_PROCESSING_MINUTES = 15

# Default/max page size for a collection's file listing — both the dedicated
# GET .../files endpoint and the inline `files` preview on GET .../{id}.
DEFAULT_FILE_LIST_LIMIT = 25
MAX_FILE_LIST_LIMIT = 200
_DOCUMENT_CALCULATION_COLLECTION_PAGE_SIZE = 2
_DOCUMENT_CALCULATION_MANIFEST_SCAN_LIMIT = 8


def _clamp_file_list_limit(limit: int) -> int:
    """Clamp to ``1..MAX_FILE_LIST_LIMIT`` — silently, never a 422.

    A caller-visible page-size input (``limit=0``, an absurdly large value)
    must not error: the web page constructs these query strings itself, and
    a validation error there would break its own pagination links.
    """
    return max(1, min(limit, MAX_FILE_LIST_LIMIT))


def _clamp_file_list_offset(offset: int) -> int:
    """Clamp to ``>= 0`` — silently, same reasoning as the limit clamp above."""
    return max(0, offset)


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------


class CreateCollectionRequest(BaseModel):
    is_folder: bool | None = Field(None, description="Keep this collection as a folder regardless of its file count.")
    name: str = Field(..., min_length=1, max_length=255)
    slug: str | None = Field(None, max_length=100)
    description: str | None = Field(None, max_length=2000)


class UpdateCollectionRequest(BaseModel):
    """The editable metadata of a collection — every field optional.

    PRESENCE is the signal, not the value: ``{"description": null}`` clears
    the description while a request that omits ``description`` leaves it
    alone. The handler reads ``model_fields_set`` for exactly that reason, so
    do NOT give these fields non-None defaults — that would erase the
    distinction the repository layer was built to keep.
    """

    name: str | None = Field(None, min_length=1, max_length=255)
    slug: str | None = Field(None, max_length=100)
    description: str | None = Field(None, max_length=2000)


class DocumentCalculationOut(BaseModel):
    title: str
    selection: str | None
    revision: str
    operation: Literal["list", "sum", "join"]


class CollectionOut(BaseModel):
    id: str
    slug: str
    name: str
    description: str | None = None
    source: dict[str, Any] | None = None
    created_by: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    document_calculations: dict[str, DocumentCalculationOut] | None = None


class CollectionListOut(BaseModel):
    items: list[CollectionOut]
    document_calculations_next_after: str | None = None


class CollectionFileOut(BaseModel):
    file_id: str
    corpus_id: str
    filename: str
    sha256: str | None = None
    file_type: str | None = None
    size_bytes: int | None = None
    parent_file_id: str | None = None
    path: str | None = None
    processing_status: str
    processing_detail: dict[str, Any] | None = None
    created_at: str | None = None
    source_url: str | None = None


class CollectionFileListOut(BaseModel):
    files: list[CollectionFileOut]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# Slug helpers
# ---------------------------------------------------------------------------

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _auto_slug(name: str) -> str:
    """Generate a URL-safe slug from a collection name.

    Falls back to ``"collection"`` for names with no alphanumerics (e.g. "!!!"),
    which would otherwise yield an empty slug (degenerate ``/library/`` URL +
    spurious 409 collisions on the second such name).

    The trailing ``strip("-")`` runs *after* the ``[:100]`` cap: truncation can
    re-expose a hyphen at the boundary (a long name whose 100th char lands on a
    word separator), so we strip once more to keep the stored slug clean.
    """
    return _SLUG_RE.sub("-", name.lower()).strip("-")[:100].strip("-") or "collection"


# ---------------------------------------------------------------------------
# Serialisation helpers
# ---------------------------------------------------------------------------


def _collection_out(row: dict, source: dict | None) -> dict:
    """The wire shape of one collection.

    ``source`` names the connected system this collection MIRRORS —
    ``{type, type_label, connection_id, connection_name, paths, label}``
    (``src/collection_sources.py``) for a collection some connection's scope
    feeds, ``None`` for one people upload into by hand. It is derived from
    the connection's scope pointer at read time, never stored on the row.
    Present on every surface that shows a collection so an agent asked for
    "the SOW in SharePoint" can see that ``00_Customers`` IS the SharePoint
    mirror instead of hunting for a mount (TEAG-21).
    """
    return {
        "id": row["id"],
        "slug": row["slug"],
        "name": row["name"],
        "description": row["description"],
        "source": source,
        "created_by": row["created_by"],
        "created_at": str(row["created_at"]) if row.get("created_at") else None,
        "updated_at": str(row["updated_at"]) if row.get("updated_at") else None,
    }


def _files_out(rows: list[dict], scope: ReadScope) -> list[dict]:
    urls = source_urls_for_files(scope, (row["id"] for row in rows))
    return [_file_out(row, source_url=urls.get(row["id"])) for row in rows]


def _file_out(row: dict, source_url: str | None = None) -> dict:
    from src.ingest.spreadsheet import XLSX_SCHEMAS_KEY

    turn_marks.note_file_revisions([(row["id"], row["sha256"])])
    detail = row.get("processing_detail")
    if detail is not None:
        detail = {key: value for key, value in detail.items() if key != XLSX_SCHEMAS_KEY}
    return {
        "file_id": row["id"],
        "corpus_id": row["corpus_id"],
        "filename": row["filename"],
        "sha256": row["sha256"],
        "file_type": row["file_type"],
        "size_bytes": row["size_bytes"],
        "parent_file_id": row.get("parent_file_id"),
        "path": row.get("path"),
        "processing_status": row["processing_status"],
        "processing_detail": detail,
        "created_at": str(row["created_at"]) if row.get("created_at") else None,
        "source_url": source_url,
    }


# ---------------------------------------------------------------------------
# Collection CRUD
# ---------------------------------------------------------------------------


@router.post("", status_code=201)
async def create_collection(
    payload: CreateCollectionRequest,
    user: dict = Depends(get_current_user),
):
    """Create a new file corpus (any authenticated user).

    The corpus is owned by the creator (``created_by``) and is private to
    them — reachable via ownership without a ``resource_grants`` row (see
    ``can_access_collection``). Admins may additionally grant a corpus to
    groups to share it.

    Returns the created collection object (id, slug, name, …).
    ``slug`` is auto-generated from ``name`` when omitted, and an explicit
    ``slug`` is normalized to a URL-safe form (``[a-z0-9-]``) so it always
    resolves via ``/library/{slug}``; a collision on the unique slug index
    returns **409**.
    """
    # Always normalise through _auto_slug so the stored slug is URL-safe
    # ([a-z0-9-]) and reachable via /library/{slug}, whether it was admin-
    # provided or derived from the name. An explicit slug like "my/collection"
    # becomes "my-collection"; a whitespace-only or all-symbol slug collapses to
    # empty and falls back to the name (then _auto_slug's "collection" default).
    name = payload.name.strip()
    if not has_visible_character(name):
        raise HTTPException(
            status_code=400,
            detail="collection_name_empty: a collection needs a name with at least one visible character.",
        )
    slug = _auto_slug(payload.slug) if (payload.slug or "").strip() else _auto_slug(name)
    repo = file_corpora_repo()
    try:
        corpus_id = repo.create(
            name=name,
            slug=slug,
            description=payload.description,
            created_by=user["id"],
            origin=FOLDER_ORIGIN if payload.is_folder else "uploaded",
        )
    except Exception as exc:
        # DuckDB raises ConstraintException; PG raises IntegrityError.
        # Both contain "slug" in the message for a UNIQUE collision.
        err = str(exc).lower()
        if "unique" in err or "duplicate" in err or "constraint" in err:
            raise HTTPException(
                status_code=409,
                detail=f"collection_slug_conflict:{slug}",
            ) from exc
        raise

    row = repo.get(corpus_id)
    logger.info("collection created id=%s slug=%s by=%s", corpus_id, slug, user.get("email"))
    # Onboarding step "Add or share something": bringing your own knowledge in
    # starts here — the Library's upload flow creates the collection first, then
    # posts the files into it.
    mark_journey(user.get("id"), catalog_discovered=True)
    return _collection_out(row, None)


def _accessible_corpus_ids(user) -> list[str]:
    """The collection ids the caller may access (fail-closed).

    Resolves the set **once** via ``accessible_collection_ids`` (admin -> None
    => every collection; restricted principals get their
    intersection set; other non-admins get granted collections plus the ones
    they own) instead of a per-row check. Goes through the repository factory
    (no raw DuckDB conn) → correct on the Postgres backend.
    """
    from app.auth.super_admin import private_collection_ids_of_others

    allowed = read_scope_for_request(user).accessible_collection_ids
    rows = file_corpora_repo().list_all()
    withheld = private_collection_ids_of_others(user, rows)
    return [r["id"] for r in rows if (allowed is None or r["id"] in allowed) and r["id"] not in withheld]


def _add_document_calculations(items: list[dict], after: str, operation: str | None) -> str | None:
    from app.api.document_queries import current_review_manifest
    from src.ingest.document_source_access import collections_reserved_for_connections
    from src.ingest.document_source_config import reviewed_manifest_approvals
    from src.ingest.reviewed_text_evidence import reviewed_calculations

    approved = collections_reserved_for_connections(reviewed_manifest_approvals().keys())
    candidates = sorted(
        (item for item in items if item["id"] > after and item["id"] in approved),
        key=lambda item: item["id"],
    )
    published = 0
    for examined, item in enumerate(candidates[:_DOCUMENT_CALCULATION_MANIFEST_SCAN_LIMIT], start=1):
        if manifest := current_review_manifest(item["id"]):
            calculations = reviewed_calculations(manifest)
            if operation is not None:
                calculations = {name: entry for name, entry in calculations.items() if entry["operation"] == operation}
            if calculations:
                item["document_calculations"] = calculations
                published += 1
        if (
            published == _DOCUMENT_CALCULATION_COLLECTION_PAGE_SIZE
            or examined == _DOCUMENT_CALCULATION_MANIFEST_SCAN_LIMIT
        ):
            return item["id"] if examined < len(candidates) else None
    return None


@router.get("", response_model=CollectionListOut, response_model_exclude_unset=True)
def list_collections(
    response: Response,
    document_calculations_after: Annotated[
        str | None,
        Query(
            max_length=255,
            description="Discover approved calculations. Send an empty string for the first page, or the returned cursor.",
        ),
    ] = None,
    document_calculations_operation: Annotated[
        Literal["list", "sum", "join"] | None,
        Query(
            description="Discover only approved calculations with this operation. Keep it when following the cursor."
        ),
    ] = None,
    user=Depends(get_current_user),
):
    """List accessible Collections and optionally discover their approved calculations."""
    reader = read_scope_for_management(user)
    from app.auth.super_admin import withheld_collection_ids

    withheld = withheld_collection_ids(user)
    rows = [r for r in file_corpora_repo().list_all() if reader.can_read_corpus(r["id"])]
    sources = collection_sources(reader)
    items = [
        {**_collection_out(r, sources.get(r["id"])), "description": None}
        if r["id"] in withheld
        else _collection_out(r, sources.get(r["id"]))
        for r in rows
    ]
    payload: dict[str, Any] = {"items": items}
    if (document_calculations_after is not None or document_calculations_operation is not None) and not isinstance(
        user, ChannelPrincipal
    ):
        response.headers["Cache-Control"] = "private, no-store"
        payload["document_calculations_next_after"] = _add_document_calculations(
            items, document_calculations_after or "", document_calculations_operation
        )
        if document_calculations_operation is not None:
            payload["items"] = [item for item in items if item.get("document_calculations")]
    return payload


def _document_search_scope(user, scope: ReadScope, corpus_id: str | None = None) -> tuple[ReadScope, list[str]]:
    from app.services.corpus_file_access import standalone_file_grants
    from src.audience_classes import text_withheld_collection_ids

    allowed = _accessible_corpus_ids(user)
    if corpus_id is not None:
        allowed = [cid for cid in allowed if cid == corpus_id]
    grants = standalone_file_grants(scope, allowed, corpus_id=corpus_id)
    narrowed = scope.narrowed(allowed)
    if not grants:
        return narrowed, allowed
    withheld = text_withheld_collection_ids(user, {parent["id"] for parent, _ in grants})
    direct_files = tuple((row["id"], parent["id"]) for parent, row in grants if parent["id"] not in withheld)
    return dataclasses.replace(narrowed, direct_search_files=direct_files), allowed


def _empty_search_hint(
    searched: int,
    corpus_id: str | None,
    *,
    still_indexing: int = 0,
    formats: list[str] | None = None,
    shared_files: int = 0,
    path_prefix: str | None = None,
) -> str:
    """Why an empty search is empty, in terms the caller can act on.

    Two different diagnoses share one empty ``results``:

    * ``searched == 0`` — genuinely nothing to search. Telling this caller
      to rephrase would send them in circles; they need a grant.
    * ``searched > 0`` — the corpora were read and nothing matched. The
      three behaviours below are the ones that make a *reasonable* query
      miss, so they are named explicitly rather than left to be inferred
      from a silent empty list:

      - matching is whole-word — ``test`` does not find ``Testovaci``;
      - there is no wildcard — ``*`` and ``""`` return nothing, not
        everything, so "show me what is in here" has no query form.
    """
    if searched == 0 and not shared_files:
        if corpus_id:
            return (
                "That collection is not accessible to you, so nothing was searched. "
                "Ask an admin to share it, or call collections_list to see what you can reach."
            )
        return (
            "No collections are shared with you yet, so nothing was searched. "
            "This is an access question, not a query one — call collections_list to confirm, "
            "then ask an admin to grant a collection."
        )
    sources = []
    if searched:
        sources.append("the selected collection" if corpus_id else f"{searched} accessible collection(s)")
    if shared_files:
        sources.append("individually shared documents")
    scope = " and ".join(sources)
    indexing = (
        f"{still_indexing} of the searched collection(s) is still on its first sync and nothing in it is "
        "searchable yet, so the document may be there: say so briefly and suggest trying again later. "
        if still_indexing
        else ""
    )
    location = f"under the selected folder in {scope}" if path_prefix else f"in {scope}"
    if formats:
        listed = ", ".join(ext.upper() for ext in formats)
        outcome = (
            f"Searched for {listed} documents {location}"
            if shared_files
            else f"Searched only {listed} files {location}"
        )
        return indexing + (
            f"{outcome} and found no match. Files in other "
            "formats were not searched, so the document may be one of them: search again "
            "without the format filter before concluding it is not there."
        )
    if path_prefix:
        outcome = f"Found no match {location}. Try searching without the folder filter. "
    else:
        outcome = (
            f"Searched {scope} and found no match. Everything shared with this account "
            "was searched, so an empty result is NOT evidence that access is missing — "
            "far more often it is the wording. (This cannot speak for anything that "
            "has not been shared with you: a term naming that will not match here "
            "either.) "
        )
    return (
        indexing
        + outcome
        + (
            "Note: matching is whole word (`test` will not find "
            "`Testovaci`) and there is no wildcard (`*` and an empty query return nothing). "
            "File names are searched too, as a fallback when no document body matches — so "
            "nothing here matched either. Try a distinctive word you expect inside the "
            "document, or call collection_get to list the files first."
        )
    )


def _truncated_note(cap: int | None, source: str | None, *, timed_out: bool = False) -> str:
    """What a capped candidate scan actually means, per candidate path.

    One ``truncated`` flag covered two very different events and this note
    described only the first, so the second read as a lie. Body path capped:
    more PASSAGES matched the query terms than one request will rank — the
    query is genuinely broad. Filename path capped: more FILE NAMES matched
    than will fit, which on a real corpus a term like "ai" does on its own
    (the match is substring, not whole word) and says nothing at all about
    how broad the query is. Observed live: a search whose body candidates
    numbered ZERO carried "this collection set has more than 5,000 chunks
    matching your query terms", which told the agent to narrow a query that
    had in fact matched no passage whatsoever.
    """
    from src.ingest.retrieval import BROAD_CORPUS_HINT, TIMED_OUT_NOTE

    n = f"{cap:,}" if cap is not None else "the configured limit"
    if timed_out:
        return TIMED_OUT_NOTE
    if source == "filename":
        return (
            f"More than {n} FILE NAMES in scope matched your query terms (name matching is "
            "substring, not whole word), so the name-based fallback read only part of them. "
            "No passage TEXT hit this limit, so this is not a sign that your query is too "
            f"broad for the documents themselves. {BROAD_CORPUS_HINT}"
        )
    both = " (file-name matches hit the same limit.)" if source == "both" else ""
    return (
        f"This collection set has more than {n} chunks matching your query terms; the search "
        f"ran over the {n} best of them, not the full corpus.{both} {BROAD_CORPUS_HINT}"
    )


@router.get("/search")
async def search_collections(
    q: str = Query(..., max_length=2000, description="Search query, at most 2,000 characters"),
    k: int = 10,
    corpus_id: str | None = None,
    path_prefix: str | None = None,
    format: list[str] | None = Query(
        None,
        description=(
            "Only files of these formats (file extension without the dot, case-insensitive). "
            "Repeat the parameter for several, e.g. `?format=pdf&format=docx`. Blank means no filter."
        ),
    ),
    body_only: bool = False,
    count_mentions: list[str] | None = Query(
        None,
        description=(
            "Also count the readable documents that contain any of these words or phrases. Repeat the "
            "parameter for several, e.g. `?count_mentions=incident&count_mentions=incidents`."
        ),
    ),
    user=Depends(get_current_user),
    scope: ReadScope = Depends(get_read_scope),
):
    """Hybrid search across the caller's accessible collections.

    Fail-closed: only the caller's granted collections are searched; an
    optional ``corpus_id`` narrows to one (ignored if not accessible). Declared
    before ``/{collection_id}`` so ``search`` isn't captured as a collection id.

    The response carries ``retrieval`` (``hybrid | lexical_only``) so clients
    can tell semantic-scored results from the lexical-only degradation that
    kicks in when the embeddings extra is not installed (#898).

    An empty result also carries ``searched_collections`` and a ``hint``.
    Nothing in a bare ``[]`` separates "you cannot see any collection" from
    "your words are not in the text", and an agent handed that ambiguity
    picks the scarier reading: observed live, a chat agent searched six
    ways, found nothing, and told the owner of the file "I don't have
    access to your files or collections" — which then became the
    conversation's permanent title. The count is what makes the difference
    checkable, and the hint names the three engine behaviors that make a
    reasonable query miss (see ``src.ingest.retrieval``).

    ``body_only=true`` returns only passages whose text matched: the file-name
    fallback is skipped, so files matched by name cannot take the ``k`` slots
    a caller listing content matches needs.

    Very large corpora are bounded server-side: candidate selection runs in
    SQL under ``min(knowledge.retrieval.max_candidate_chunks,
    collections.search_max_chunks)`` (P0 OOM fix 2026-09 × #2151 — see
    ``src.ingest.retrieval``'s "Scale bounds"). When that bound is hit the
    response carries ``truncated: true`` (plus ``truncated_cap`` and a
    ``truncated_note``) and the additive ``candidates_capped: true`` —
    the same event under both names — instead of ranking every accessible
    chunk; narrow with ``corpus_id`` or a more specific query to search the
    excluded rest. A query with no usable term to narrow BY that still hits
    the bound is refused with a typed ``422 search_query_too_broad`` rather
    than ranking an arbitrary slice — and so is a capped scan that ranked
    NOTHING (``reason: "capped_no_match"``), which used to come back as a
    plain empty list that no caller could tell from "no such document
    exists". A search backend outage answers a typed ``503
    search_unavailable`` instead of an anonymous server error.

    ``path_prefix`` narrows the search to files under one folder within the
    collections in scope — a crawled bucket is routinely ONE collection
    holding every client's documents, so ``corpus_id`` alone could not
    express "only this engagement's folder".

    ``format`` (repeatable) narrows the search to files whose extension is one
    of the given values (``pdf``, ``docx``, ``md`` ...; case-insensitive, no
    dot). It is applied while candidates are selected, not to the top ``k``
    afterwards, so a format filter never hides a real match. Blank values mean
    no filter; a value that is not a short alphanumeric extension, or more than
    ``MAX_FORMATS`` values, is a 422. The applied list is echoed in
    ``searched_in.formats`` (``null`` when unfiltered).

    ``count_mentions`` (repeatable, rollout switch ``collections_mention_count``)
    adds a ``mentions`` block: how many readable documents in the same scope
    contain any of the given words or phrases, whole and exact, plus their
    ontology names while ``ontology_query_map`` is on. ``status`` is
    ``complete``, ``incomplete`` (``time_limit``, or ``unread_files`` when some
    files have no searchable text, so ``documents`` is a lower bound) or
    ``unavailable`` (``switched_off``, ``requires_postgres``). ``listed`` holds
    up to 50 of the documents, each with one passage to cite. Documents whose
    text is withheld from the caller are neither counted nor listed.
    """
    from starlette.concurrency import run_in_threadpool

    from src.chat_channels.guard_rail_gate import gate_data_tool

    await run_in_threadpool(
        gate_data_tool,
        user,
        "collections_search",
        {"collection_id": corpus_id},
        description="A search across the collections this member can read.",
    )
    from src.ingest.index_progress import index_progress
    from src.ingest.retrieval import (
        BROAD_CORPUS_HINT,
        SearchQueryTooBroad,
        retrieval_mode,
        search_with_meta,
    )
    from src.search import mentions as mention_count

    # A BLANK `corpus_id` means "no filter", not "the collection whose id is
    # the empty string". `is not None` accepted `?corpus_id=` — which every
    # HTML form and most clients send for an unset optional — narrowed the
    # allowed list to nothing, and then landed in the hint's `searched == 0`
    # branch, telling a caller with plenty of access that no collections are
    # shared with them: the exact wrong conclusion this change set exists to
    # prevent, produced by the fix for it. (Devin Review on this PR.)
    corpus_id = corpus_id or None
    # Same "blank means no filter" rule as `corpus_id` above: `?path_prefix=`
    # is what an unset optional looks like on the wire, and treating it as a
    # real prefix would scope the search to files whose path starts with the
    # empty string — harmless by luck rather than by design, and the
    # opposite of harmless the day the clause changes shape.
    path_prefix = (path_prefix or "").strip() or None
    formats = _clean_formats(format)
    try:
        mentions = mention_count.clean_mentions(count_mentions)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=(
                f"count_mentions takes at most {mention_count.MAX_MENTIONS} words or phrases, each with a letter "
                f"or digit and at most {mention_count.MAX_MENTION_CHARS} characters"
            ),
        ) from exc
    k = max(1, min(k, 50))
    try:
        scope, allowed = await run_in_threadpool(_document_search_scope, user, scope, corpus_id)
        # #2151: search_with_meta does a DB fetch + pure-Python IDF/cosine
        # ranking over up to `collections.search_max_chunks` rows — real CPU
        # + I/O work that must not run inline on the event loop and block
        # every other request this process is serving. `asyncio.to_thread`
        # is this codebase's established offload idiom for exactly this
        # (e.g. `app/api/mcp/foundation_tools.py`'s
        # `graph_repo().count_visible_nodes_by_type` call).
        meta = await asyncio.to_thread(
            search_with_meta,
            scope,
            q,
            k=k,
            path_prefix=path_prefix,
            formats=formats,
            body_only=body_only,
            document_pilot=bool(corpus_id),
        )
        counted = (
            await asyncio.to_thread(
                mention_count.count_mentions, scope, mentions, path_prefix=path_prefix, formats=formats
            )
            if mentions
            else None
        )
    except SearchQueryTooBroad as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "search_query_too_broad",
                # WHICH of the two situations this is, because the next step
                # differs: rephrase a query that had no real word in it;
                # narrow the SCOPE when the cap ate a query that did.
                "reason": exc.reason,
                "hint": (
                    BROAD_CORPUS_HINT
                    if exc.reason == "no_usable_term"
                    else (
                        "This search reached its candidate or time limit before finding a match, so it "
                        "read only part of the documents in scope — an empty result here is NOT "
                        "evidence the document is absent. " + BROAD_CORPUS_HINT
                    )
                ),
                "cap": exc.cap,
                "chunk_count": exc.chunk_count,
            },
        ) from exc
    except (MemoryError, sa.exc.OperationalError, sa.exc.DBAPIError) as exc:
        # #2151: a genuinely oversized candidate set (or a DB-side timeout/
        # connection failure while fetching one) must fail typed and loud
        # server-side, never as the anonymous 500 the app-wide catch-all
        # would otherwise turn it into. Anything else (a real bug) still
        # propagates unchanged.
        logger.warning("collections search unavailable (collection=%s): %s", corpus_id, exc)
        raise HTTPException(
            status_code=503,
            detail={
                "error": "search_unavailable",
                "hint": (
                    "Search is temporarily unavailable — retry shortly, or narrow with "
                    "collection_id or a more specific query."
                ),
            },
        ) from exc
    results = meta["results"]

    # Chunks must not leak what claims withhold (spec §9): a tiered
    # collection's snippets are silently dropped for a caller below its top
    # audience class — same rule as the raw/preview endpoints, no separate
    # hint (the caller already knows the collection is searched; they just
    # don't see this file's text). Memoized per corpus_id since a search
    # commonly returns several chunks from the same collection/file.
    visible_cache: dict[str, bool] = {}

    def _chunk_text_visible(corpus_id: str | None) -> bool:
        if not corpus_id:
            return True
        if corpus_id not in visible_cache:
            visible_cache[corpus_id] = _document_text_visible(user, corpus_id)
        return visible_cache[corpus_id]

    results = [r for r in results if _chunk_text_visible(r.get("corpus_id"))]
    await run_in_threadpool(_attach_paths, results)
    turn_marks.note_files(r.get("file_id") for r in results)
    payload: dict = {"results": results, "retrieval": await run_in_threadpool(retrieval_mode)}
    if counted is not None:
        listed = counted.get("listed") or []
        await run_in_threadpool(_attach_paths, listed)
        turn_marks.note_files(r.get("file_id") for r in listed)
        payload["mentions"] = counted
    if meta.get("ontology_terms"):
        payload["ontology_terms"] = meta["ontology_terms"]
    payload["searched_in"] = await run_in_threadpool(_searched_in, allowed, path_prefix, formats)
    shared_files = len(scope.direct_search_files)
    if shared_files:
        payload["shared_documents_in_scope"] = shared_files
    if meta["truncated"]:
        # The bounded candidate scan filled its cap — `min(knowledge.
        # retrieval.max_candidate_chunks, collections.search_max_chunks)`,
        # see `src.ingest.retrieval.search_with_meta` — so some matching
        # chunk may have been left out; disclosed rather than silently
        # ranking a partial corpus. One event, two additive field families:
        # `truncated`/`truncated_cap`/`truncated_note` (#2151) and
        # `candidates_capped` (the P0 OOM fix, 2026-09). `k` bounds
        # `results` regardless, so this response is never large enough for
        # the MCP tool-output budget compaction (src.mcp_tooling.
        # compact_search_results, which reuses `truncated`/`truncated_note`
        # for a DIFFERENT reason — wire-size shortening) to collide with
        # this note in practice.
        payload["truncated"] = True
        payload["truncated_cap"] = meta["cap"]
        # The machine-readable half of the note. Emitting only the prose was a
        # real gap, not a nicety: the workspace prompt's own document-search
        # rails tell an agent to branch on `truncated_source` ("file NAMES
        # overflowed, which says nothing about how broad your query is"), and
        # the field was never on the wire for it to read. (Devin Review on
        # #2420.)
        payload["truncated_source"] = meta.get("truncated_source")
        payload["truncated_note"] = _truncated_note(
            meta["cap"], payload["truncated_source"], timed_out=bool(meta.get("timed_out"))
        )
        payload["candidates_capped"] = True
    if allowed and (progress := await asyncio.to_thread(index_progress, allowed)):
        payload["indexing"] = progress
    if not results:
        payload["searched_collections"] = len(allowed)
        syncing = await run_in_threadpool(_collections_first_syncing, allowed)
        if syncing:
            payload["still_indexing"] = len(syncing)
            payload["still_indexing_names"] = syncing[:_SEARCHED_NAMES_SHOWN]
        payload["hint"] = _empty_search_hint(
            len(allowed),
            corpus_id,
            still_indexing=len(syncing),
            formats=formats,
            shared_files=shared_files,
            path_prefix=path_prefix,
        )
    return payload


_SEARCHED_NAMES_SHOWN = 5


def _attach_paths(results: list[dict]) -> None:
    files = corpus_files_repo()
    corpora = file_corpora_repo()
    paths: dict[str, str | None] = {}
    slugs: dict[str, str | None] = {}
    names: dict[str, str | None] = {}
    for hit in results:
        file_id = hit.get("file_id")
        if file_id:
            if file_id not in paths:
                row = files.get(file_id)
                paths[file_id] = row.get("path") if row else None
            hit["path"] = paths[file_id]
        corpus_id = hit.get("corpus_id")
        if corpus_id:
            if corpus_id not in slugs:
                corpus = corpora.get(corpus_id)
                slugs[corpus_id] = corpus.get("slug") if corpus else None
                names[corpus_id] = corpus.get("name") if corpus else None
            hit["collection_slug"] = slugs[corpus_id]
            hit["collection_name"] = names[corpus_id]


MAX_FORMATS = 64
_FORMAT_RE = re.compile(r"^[a-z0-9]{1,10}$")


def _clean_formats(raw: list[str] | None) -> list[str] | None:
    out: list[str] = []
    for value in raw or []:
        ext = (value or "").strip().lstrip(".").lower()
        if not ext:
            continue
        if not _FORMAT_RE.match(ext):
            raise HTTPException(status_code=422, detail="format must be a file extension such as pdf or docx")
        if ext not in out:
            out.append(ext)
    if len(out) > MAX_FORMATS:
        raise HTTPException(status_code=422, detail=f"at most {MAX_FORMATS} formats can be given")
    return out or None


def _searched_in(corpus_ids: list[str], path_prefix: str | None, formats: list[str] | None = None) -> dict:
    wanted = set(corpus_ids)
    names = sorted((row.get("name") or row["id"]) for row in file_corpora_repo().list_all() if row["id"] in wanted)
    return {
        "count": len(wanted),
        "names": names[:_SEARCHED_NAMES_SHOWN],
        "path_prefix": path_prefix,
        "formats": formats,
    }


def _collections_first_syncing(corpus_ids: list[str]) -> list[str]:
    repo = corpus_files_repo()
    counts = repo.status_counts_for_corpora(list(corpus_ids))
    in_flight = repo.in_flight_counts_for_corpora(list(corpus_ids))
    syncing = {
        corpus_id for corpus_id, statuses in counts.items() if not statuses.get("indexed") and in_flight.get(corpus_id)
    }
    if not syncing:
        return []
    return sorted((row.get("name") or row["id"]) for row in file_corpora_repo().list_all() if row["id"] in syncing)


def collection_detail_payload(collection_id: str, user: dict, conn) -> dict | None:
    """A collection's metadata + a bounded preview of its files — same shape
    `GET /api/collections/{collection_id}` returns, shared with
    `build_library_detail` for the Library's `files` kind (spec §3.3:
    "collections/files: files and formats"). Every Library `files` row,
    loose file included, names a `file_corpora` row (a loose file is
    modeled as a single-file collection), so one lookup covers both.

    Returns ``None`` when the collection does not exist. RBAC is NOT
    re-checked here (unlike the route, which still gates itself with
    `require_collection_access`): a Library `files` row only exists for a
    collection `build_library_model` already decided this caller may see.
    `conn` is accepted for signature symmetry with the other
    `_DETAIL_BUILDERS` entries and is unused; `user` is the authenticated
    request principal the file listing is scoped to.
    """
    row = file_corpora_repo().get(collection_id)
    if not row:
        return None
    scope = read_scope_for_request(user)
    cf_repo = corpus_files_repo()
    files = cf_repo.list_for_corpus(collection_id, limit=DEFAULT_FILE_LIST_LIMIT, scope=scope)
    files_total = cf_repo.count_for_corpus(collection_id, scope=scope)
    return {
        **_collection_out(row, collection_source(row["id"], scope)),
        "files": _files_out(files, scope),
        "files_total": files_total,
        "files_truncated": files_total > len(files),
    }


@router.get("/{collection_id}")
def get_collection(
    collection_id: str,
    user=Depends(require_collection_read("{collection_id}")),
):
    """Return a collection's metadata + a bounded preview of its files.

    Requires the caller to hold a grant on this collection (admins exempt).
    A caller without one gets the gate's **403** whether or not the
    collection exists; a caller who passes the gate gets **404** for a
    missing or soft-deleted one.

    ``files`` is capped at ``DEFAULT_FILE_LIST_LIMIT`` (oldest-first, the
    ordering this endpoint always used) — ``files_total`` is the collection's
    real file count and ``files_truncated`` says whether ``files`` is the
    whole thing or a preview of it. A caller that needs the rest, or wants to
    search/paginate/filter, uses ``GET /{collection_id}/files``.
    """
    from app.api.document_queries import current_review_manifest
    from src.chat_channels.guard_rail_gate import gate_data_tool
    from src.ingest.reviewed_text_evidence import reviewed_calculations, reviewed_query_schema

    gate_data_tool(
        user,
        "collection_get",
        {"collection_id": collection_id},
        description="One collection this member can read: its files and preview.",
    )
    payload = collection_detail_payload(collection_id, user, None)
    if payload is None:
        raise HTTPException(status_code=404, detail="collection_not_found")
    if manifest := current_review_manifest(collection_id):
        if planning_schema := reviewed_query_schema(manifest):
            payload["document_query_schema"] = planning_schema
        if calculations := reviewed_calculations(manifest):
            payload["document_calculations"] = calculations
    return payload


def _purge_derived_tabular_rows(corpus_id: str) -> None:
    """Remove derived table_registry rows + parquet files for a corpus.

    Called synchronously from both ``delete_file`` (single-file variant, by
    table_id) and ``delete_collection`` (corpus-wide variant). After removing
    registry rows we call ``orchestrator.rebuild_source`` so the master views
    in ``analytics.duckdb`` no longer expose the deleted table(s). Best-effort:
    a rebuild failure is logged but not raised — the durable artifacts (registry
    + parquet) are already gone.
    """

    from src.orchestrator import rebuild_mutex

    with rebuild_mutex():
        deleted_ids = table_registry_repo().delete_for_corpus(corpus_id)
    if not deleted_ids:
        return
    _remove_derived_tables(f"collection_{corpus_id}", deleted_ids)


def _remove_derived_tables(source_name: str, table_ids: list[str], *, rebuild: bool = True) -> set[str]:
    from src.db import _get_data_dir
    from src.orchestrator import SyncOrchestrator, drop_extract_tables, rebuild_mutex

    extracts_dir = _get_data_dir() / "extracts"
    parquets = [p for table_id in table_ids for p in extracts_dir.glob(f"collection_*/data/{table_id}.parquet")]
    source_names = {source_name} | {p.parent.parent.name for p in parquets}

    with rebuild_mutex():
        for parquet in parquets:
            try:
                parquet.unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("could not remove parquet %s: %s", parquet, exc)

        for name in source_names:
            ext_db = extracts_dir / name / "extract.duckdb"
            if ext_db.exists():
                try:
                    drop_extract_tables(ext_db, table_ids)
                except Exception as exc:
                    logger.warning("could not clean extract.duckdb for %s: %s", name, exc)

    if rebuild:
        for name in source_names:
            try:
                SyncOrchestrator().rebuild_source(name)
            except Exception as exc:
                logger.warning("rebuild_source(%s) after derived-table purge failed: %s", name, exc)

    from app.api.v2_catalog import invalidate_for_table

    for table_id in table_ids:
        invalidate_for_table(table_id)
    return source_names


def _schedule_derived_purge(corpus_id: str, file_id: str | None = None) -> None:
    """Route a derived-table purge to the right executor.

    Worker-role process (single-box ``all``) → run the purge inline, exactly
    as before. Process WITHOUT the worker role (role-split ``api`` replica) →
    enqueue the ``collections-purge`` job so the worker plane performs the
    extract.duckdb surgery + ``rebuild_source`` — the api plane must stay
    analytics-write-free (three-plane spec §3.1). The purge helpers are
    already tolerant of rows/files that vanished between enqueue and run
    (they no-op on missing state), so at-least-once delivery is safe.
    """
    from app.roles import Role, role_enabled

    if role_enabled(Role.WORKER):
        if file_id:
            _purge_derived_tabular_row_for_file(corpus_id, file_id)
        else:
            _purge_derived_tabular_rows(corpus_id)
        return
    from src.repositories import jobs_repo

    row = jobs_repo().enqueue(
        "collections-purge",
        payload={"corpus_id": corpus_id, "file_id": file_id},
        idempotency_key=f"collections-purge:{corpus_id}:{file_id or ''}",
    )
    logger.info(
        "api-role replica: derived purge for corpus=%s file=%s enqueued as job %s (deduped=%s)",
        corpus_id,
        file_id,
        row.get("id"),
        row.get("deduped"),
    )


def _relabel_moved_tables(table_ids: list[str], source_id: str, target_id: str) -> None:
    if not table_ids:
        return
    from app.api.v2_catalog import invalidate_for_table

    try:
        corpora = file_corpora_repo()
        source = corpora.get(source_id, include_deleted=True) or {}
        target = corpora.get(target_id) or {}
        old_labels = (collection_label(str(source.get("name") or ""), source_id), source_id)
        label = collection_label(str(target.get("name") or ""), target_id)
        _relabel_descriptions(table_registry_repo().get_many(table_ids), old_labels, label)
    except Exception as exc:
        logger.warning("move_file: could not relabel derived tables %s: %s", table_ids, exc)
    for table_id in table_ids:
        invalidate_for_table(table_id)


def _relabel_descriptions(rows: list[dict], old_labels: tuple[str, str], label: str) -> None:
    from app.api.v2_catalog import invalidate_for_table

    repo = table_registry_repo()
    for row in rows:
        renamed = renamed_upload_description(row.get("description") or "", old_labels, label)
        if renamed is not None:
            repo.set_description(row["id"], renamed)
            invalidate_for_table(row["id"])


def _derived_rows_for_file(corpus_id: str, file_id: str) -> list[dict]:
    fid_suffix = file_id_suffix(file_id)
    if not fid_suffix:
        return []
    return [
        r
        for r in table_registry_repo().list_by_source("collection")
        if r.get("bucket") == corpus_id and r.get("id", "").endswith(fid_suffix)
    ]


def _policied_derived_rows_for_file(corpus_id: str, file_id: str) -> list[dict]:
    """The derived ``table_registry`` rows for ``file_id`` that carry a SQL
    access policy.

    Matched exactly as ``_purge_derived_tabular_row_for_file`` matches the rows
    it purges, so the refusal below can never disagree with what a purge would
    actually destroy. An empty ``fid_suffix`` matches nothing (``endswith("")``
    is true for every row — it would otherwise report the whole corpus).
    """
    return [r for r in _derived_rows_for_file(corpus_id, file_id) if (r.get("access_policy_sql") or "").strip()]


def _rename_upload_descriptions(corpus_id: str, old_name: str, new_name: str) -> None:

    old_labels = (collection_label(old_name, corpus_id), corpus_id)
    label = collection_label(new_name, corpus_id)
    _relabel_descriptions(
        [r for r in table_registry_repo().list_by_source("collection") if r.get("bucket") == corpus_id],
        old_labels,
        label,
    )


def _refuse_reingest_of_policied_file(corpus_id: str, file_id: str) -> None:
    """Fail closed before a RE-INGEST purges a policied derived table.

    A derived collection table is an ordinary registered table, so an admin can
    attach a SQL access policy to it (``docs/table-access-policies.md``). The
    re-ingest doors — ``POST .../files/{id}/reingest`` and a changed-content
    re-upload at the same logical path — purge that row and re-register the
    SAME deterministic ``table_id`` as a fresh, unpolicied, distributable one.
    Both are gated by ``require_collection_access``, not ``require_admin``: an
    ordinary collection member could therefore strip an admin's policy and put
    the table back into ``agnes pull``'s manifest.

    The policy is NOT carried across the re-ingest instead: the replacement
    file may have different columns, so the old policy could reference a column
    that no longer exists — silently reinstating it would be a policy that
    fails open at the first read. An admin clears it deliberately.

    A plain file DELETE is untouched (the data goes with the row, so nothing is
    disclosed) and so is an unchanged-content resync (it purges nothing).
    """
    policied = _policied_derived_rows_for_file(corpus_id, file_id)
    if not policied:
        return
    raise HTTPException(
        status_code=409,
        detail={
            "reason": "access_policy_protected_row",
            "table_id": policied[0]["id"],
            "fix": "an admin must clear the table's access policy before the file can be re-ingested",
        },
    )


def _purge_derived_tabular_row_for_file(corpus_id: str, file_id: str, *, rebuild: bool = True) -> set[str]:
    """Variant of ``_purge_derived_tabular_rows`` for a single file deletion.

    The table_id encoding is defined in ``src/ingest/tabular.py``::

        fid_suffix = file_id.replace("cf_", "")[:8]
        table_id = f"collection_{corpus_id}_{base}_{fid_suffix}"

    Rather than re-derive the base from the filename (fragile), we query the
    registry directly for the row whose ``source_table`` ends with the
    fid_suffix, which is a unique-enough discriminator for a given corpus.
    """
    source_name = f"collection_{corpus_id}"
    matching = _derived_rows_for_file(corpus_id, file_id)
    if not matching:
        return set()
    for row in matching:
        table_registry_repo().unregister(row["id"])

    return _remove_derived_tables(source_name, [row["id"] for row in matching], rebuild=rebuild)


class ReingestRefused(RuntimeError):
    pass


POLICY_REFUSAL_REASON = (
    "access_policy_protected_row: an admin must clear the table's access policy before the file can be re-ingested"
)


def _reingest_detail(row: dict, tables: list[dict]) -> dict:
    from src.ingest.runner import is_xlsx_file
    from src.ingest.spreadsheet import XLSX_SCHEMAS_KEY
    from src.ingest.tabular import existing_xlsx_schemas

    detail = row.get("processing_detail") or {}
    if not tables or not is_xlsx_file(row):
        return detail
    table_ids = [table["id"] for table in tables]
    schemas = existing_xlsx_schemas(table_ids, detail.get(XLSX_SCHEMAS_KEY) or {}, row)
    return {
        **detail,
        XLSX_SCHEMAS_KEY: schemas,
        "derived_table_id": detail.get("derived_table_id") or table_ids[0],
        "derived_table_ids": table_ids,
    }


def _reingest_without_rebuild(corpus_id: str, file_id: str, owe: Callable[[str], None]) -> None:
    from src.ingest.runner import ingest_file, is_tabular_file, is_xlsx_file

    if _policied_derived_rows_for_file(corpus_id, file_id):
        raise ReingestRefused(
            f"access_policy_protected_row: derived table for file {file_id} in collection "
            f"{corpus_id} carries an access policy; an admin must clear it before the file "
            "can be re-ingested"
        )
    row = corpus_files_repo().get(file_id)
    tables = _derived_rows_for_file(corpus_id, file_id)
    preserve_tables = bool(tables and row and is_xlsx_file(row))
    if row and preserve_tables:
        detail = _reingest_detail(row, tables)
        if detail != (row.get("processing_detail") or {}):
            corpus_files_repo().set_status(file_id, status=row["processing_status"], detail=detail)
    elif tables:
        owe(corpus_id)
        sources = _purge_derived_tabular_row_for_file(corpus_id, file_id, rebuild=False)
        for other in sources - {f"collection_{corpus_id}"}:
            owe(other.removeprefix("collection_"))
    try:
        status = ingest_file(file_id, defer_rebuild=True)
        if preserve_tables and status == "processing":
            current = corpus_files_repo().get(file_id) or {}
            detail = current.get("processing_detail") or {}
            kept = set(detail.get("derived_table_ids") or ())
            obsolete = [table["id"] for table in tables if table["id"] not in kept]
            if kept and obsolete:
                for table_id in obsolete:
                    table_registry_repo().unregister(table_id)
                sources = _remove_derived_tables(f"collection_{corpus_id}", obsolete, rebuild=False)
                for other in sources:
                    owe(other.removeprefix("collection_"))
    finally:
        if row and is_tabular_file(row):
            owe((corpus_files_repo().get(file_id) or row)["corpus_id"])


def _reingest_queued_file(corpus_id: str, file_id: str) -> None:
    from src.ingest.collection_rebuild import schedule_collection_rebuild

    _reingest_without_rebuild(corpus_id, file_id, schedule_collection_rebuild)


def _ingest_files_then_rebuild(corpus_id: str, file_ids: list[str]) -> None:
    from src.ingest.collection_rebuild import deferring_rebuild, rebuild_collection

    touched: set[str] = set()
    with deferring_rebuild(corpus_id):
        try:
            for file_id in file_ids:
                try:
                    _reingest_without_rebuild(corpus_id, file_id, touched.add)
                except ReingestRefused:
                    _park_failed_reingest(file_id, POLICY_REFUSAL_REASON)
                except Exception:
                    logger.exception("ingest of collection file %s failed", file_id)
                    _park_failed_reingest(file_id, "reingest_failed: reingest the file")
        finally:
            for touched_id in sorted(touched):
                try:
                    rebuild_collection(touched_id)
                except Exception:
                    logger.exception("rebuild of collection %s after its ingests failed", touched_id)


def _park_failed_reingest(file_id: str, reason: str) -> None:
    cf_repo = corpus_files_repo()
    from src.ingest.runner import xlsx_schema_detail

    row = cf_repo.get(file_id) or {}
    if row.get("processing_status") == "pending":
        schemas = xlsx_schema_detail(row.get("processing_detail"))
        cf_repo.set_status(file_id, status="needs_review", detail={"tier": 1, "reason": reason, **schemas})


@router.patch("/{collection_id}")
def update_collection(
    collection_id: str,
    payload: UpdateCollectionRequest,
    user: dict = Depends(get_current_user),
):
    """Rename a collection or change its description/slug (owner, or an admin
    on a full-surface credential).

    The gate is deliberately OWNER-OR-ADMIN rather than
    ``require_collection_access``: a group grant conveys READ access, and a
    grantee renaming somebody else's collection out from under them is not a
    read. Same predicate as ``delete_collection`` below, so the two
    owner-level actions on a collection agree about who may take them.

    Presence-based, per field: a field the request omits is untouched, and
    ``description: null`` clears it. Editing NOTHING is a 400 rather than a
    silent 200 — a client that meant to change something and named no known
    field has a bug, and answering "fine" hides it.

    ``slug`` is normalized the same way ``create_collection`` normalizes it,
    so a patched slug always resolves via ``/library/{slug}``; a collision on
    the unique index returns **409**. Renaming does NOT move the slug on its
    own: the slug is this collection's URL, and silently re-deriving it from
    the new name would break every link and bookmark already pointing here.
    Callers that want the URL to follow the name pass both.

    A **source-managed** collection (fed by a connection's confirmed scope)
    is refused with the same typed **409** the upload path uses: its name is
    derived from the source scope, so a rename here would be silently
    reverted by the next sync — the "a scheduled sync must not revert a
    downstream edit" rule the semantic layer states as ``409 source_owned``.
    """
    from app.auth.session_principal import PRINCIPAL_TYPES

    if isinstance(user, PRINCIPAL_TYPES):
        # A restricted principal (co-session / agent-session) has no
        # ownership identity to check — its authority is the intersection it
        # was minted with, which conveys READ, never "rename the owner's
        # collection". Explicit per the PRINCIPAL_TYPES seam contract; without
        # it, `user["id"]` below would raise TypeError into a 500.
        raise HTTPException(status_code=403, detail="collection_not_owned")

    row = file_corpora_repo().get(collection_id)
    admin_override = bool(row) and unrestricted_admin_reaches(user, row.get("created_by"))
    if not row or not (admin_override or can_user_access_collection(user, collection_id)):
        raise HTTPException(status_code=404, detail="collection_not_found")
    if not admin_override and row.get("created_by") != user["id"]:
        raise HTTPException(status_code=403, detail="collection_not_owned")

    managing = source_managing_connection(collection_id)
    if managing:
        _refuse_source_managed(managing, operation="edit")

    sent = payload.model_fields_set
    fields: dict[str, Any] = {}

    if "name" in sent:
        name = (payload.name or "").strip()
        if has_visible_character(name):
            fields["name"] = name
        elif payload.name != row["name"]:
            raise HTTPException(
                status_code=400,
                detail="collection_name_empty: a collection must keep a name — omit the field to leave it unchanged.",
            )

    if "slug" in sent:
        # Mirror create_collection: normalise to [a-z0-9-] so the result is
        # always reachable at /library/{slug}, falling back to the (new or
        # current) name when the caller's slug collapses to nothing.
        raw = (payload.slug or "").strip()
        fields["slug"] = _auto_slug(raw) if raw else _auto_slug(fields.get("name") or row["name"])

    if "description" in sent:
        desc = payload.description
        if desc is not None:
            desc = desc.strip() or None  # "" is how a form clears a textarea
        fields["description"] = desc

    if not fields:
        if "name" in sent:
            return _collection_out(row, collection_source(collection_id, read_scope_for_request(user)))
        raise HTTPException(
            status_code=400,
            detail=(
                "collection_nothing_to_update: send at least one of name, slug, description "
                '— e.g. {"name": "Q3 contracts"}.'
            ),
        )

    try:
        changed = file_corpora_repo().update(collection_id, **fields)
    except Exception as exc:
        # DuckDB raises ConstraintException; PG raises IntegrityError. Same
        # detection as create_collection, so both paths answer 409 alike.
        err = str(exc).lower()
        if "unique" in err or "duplicate" in err or "constraint" in err:
            raise HTTPException(
                status_code=409,
                detail=f"collection_slug_conflict:{fields.get('slug')}",
            ) from exc
        raise
    if not changed:
        # Deleted between the read above and the write (or by a concurrent
        # caller) — 404 matches every other entity-scoped read of a gone row.
        raise HTTPException(status_code=404, detail="collection_not_found")
    if fields.get("name", row["name"]) != row["name"]:
        try:
            _rename_upload_descriptions(collection_id, row["name"], fields["name"])
        except Exception:
            logger.warning(
                "collection %s: updating its uploaded tables' descriptions failed", collection_id, exc_info=True
            )

    # Field NAMES, never their values: this row lands in the audit trail, and
    # what an admin needs from it is "who changed what about this collection",
    # not a second copy of the description.
    log_safe(
        action="collection.update",
        resource=collection_id,
        user_id=user.get("id"),
        params={"fields": sorted(fields)},
    )
    logger.info(
        "collection updated id=%s fields=%s by=%s",
        collection_id,
        sorted(fields),
        user.get("email"),
    )
    fresh = file_corpora_repo().get(collection_id)
    # A concurrent delete between the write and this read would make `fresh`
    # None: the patch really did happen, so answer from what we know rather
    # than 500 on a missing row.
    return _collection_out(fresh or {**row, **fields}, collection_source(collection_id, read_scope_for_request(user)))


@router.delete("/{collection_id}", status_code=204)
def delete_collection(
    collection_id: str,
    user: dict = Depends(get_current_user),
):
    """Soft-delete a collection (owner, or an admin on a full-surface credential).

    The creator can delete their own upload. An admin needs a full-surface
    credential (browser session, regular personal access token or
    ``agnes init --as-admin``); on a narrowed credential (``surface='stack'``)
    another person's collection is refused with 403 ``collection_not_owned``. Sets
    ``deleted_at``; the collection becomes invisible on GET list and
    returns 404 on entity-scoped reads. Derived table_registry rows, parquets,
    and extract.duckdb views are purged synchronously (they are regenerable from
    the uploaded files; soft-delete of the collection is treated as hard-delete
    for the derived rows).
    """
    from app.auth.session_principal import PRINCIPAL_TYPES

    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(status_code=403, detail="collection_not_owned")

    row = file_corpora_repo().get(collection_id)
    admin_override = bool(row) and unrestricted_admin_reaches(user, row.get("created_by"))
    if not row or not (admin_override or can_user_access_collection(user, collection_id)):
        raise HTTPException(status_code=404, detail="collection_not_found")
    if not admin_override and row.get("created_by") != user["id"]:
        raise HTTPException(status_code=403, detail="collection_not_owned")
    from contextlib import nullcontext

    from app.resource_types import ResourceType
    from src.ingest.document_source_access import reserved_connection_id
    from src.repositories import document_reader_access_repo, resource_grants_repo

    managed_connection = reserved_connection_id(collection_id)
    managed = document_reader_access_repo() if managed_connection is not None else None
    lease = managed.collection_lock(collection_id, shared=False) if managed is not None else nullcontext(True)
    with lease as acquired:
        if not acquired:
            raise HTTPException(status_code=409, detail="document_source_refresh_in_progress")
        with _corpus_file_write_lock:
            if file_corpora_repo().get(collection_id) is None:
                raise HTTPException(status_code=404, detail="collection_not_found")
            if managed is not None:
                managed.revoke_connection(managed_connection)
            file_corpora_repo().soft_delete(collection_id)
        try:
            _schedule_derived_purge(collection_id)
            _schedule_content_purge(collection_id)
        except Exception:
            file_corpora_repo().restore(collection_id)
            raise
        resource_grants_repo().delete_by_resource(ResourceType.COLLECTION.value, collection_id)
    logger.info("collection deleted id=%s by=%s", collection_id, user.get("email"))


# ---------------------------------------------------------------------------
# File upload / list / delete
# ---------------------------------------------------------------------------


def _delete_file_grants(file_id: str) -> None:
    from app.resource_types import ResourceType
    from src.repositories import resource_grants_repo

    resource_grants_repo().delete_by_resource(ResourceType.CORPUS_FILE.value, file_id)


def _purge_file_row(collection_id: str, row: dict, *, keep_blob_path: str | None = None) -> None:
    """Remove a file (and any bundle children) plus their blobs, derived
    tables, chunks, and ``corpus_files`` rows.

    Shared by ``delete_file`` and upsert-on-upload. A bundle archive owns child
    rows (``parent_file_id`` → the archive) each with their own blob, chunks
    and possibly derived tables; those are purged too — otherwise a re-uploaded
    or deleted archive leaves orphaned members that keep surfacing in search.
    Traversal is recursive to be safe, though nested archives aren't ingested.

    Ordering per row mirrors ``delete_collection``: derived purge → chunks →
    row, then blobs last. Chunks never outlive their file (they would surface
    in search with a null filename).

    Blob deletion is refcount-aware: content-addressed blobs are keyed by
    sha256 and NOT refcounted, so two rows with identical bytes share one blob.
    A blob is unlinked only once no surviving row references it — and never
    when it equals ``keep_blob_path`` (the caller just (re)stored a byte-
    identical replacement there, whose row isn't inserted yet).
    """
    cf_repo = corpus_files_repo()
    chunks_repo = corpus_chunks_repo()

    # Collect the row and all descendants (archive → members → …).
    to_delete: list[dict] = [row]
    stack = [row["id"]]
    while stack:
        for child in cf_repo.list_children(stack.pop()):
            to_delete.append(child)
            stack.append(child["id"])

    blob_paths = {r.get("storage_path") for r in to_delete if r.get("storage_path")}

    for r in to_delete:
        _schedule_derived_purge(collection_id, r["id"])
        chunks_repo.delete_for_file(r["id"])
        cf_repo.delete(r["id"])
        _delete_file_grants(r["id"])

    # Rows are gone now, so count reflects only survivors. Skip the just-stored
    # replacement blob and any blob another (unrelated) row still references.
    for blob in blob_paths:
        if blob == keep_blob_path:
            continue
        if cf_repo.count_by_storage_path(collection_id, blob) == 0:
            delete_corpus_file(blob)


def _schedule_content_purge(collection_id: str, mode: str = "all", release: dict | None = None) -> None:
    from src.repositories import jobs_repo

    jobs_repo().enqueue(
        "collections-purge",
        payload={"corpus_id": collection_id, "purge_content": mode, **(release or {})},
        idempotency_key=f"collections-purge:{collection_id}:content:{mode}",
    )


def _sweep_facts_orphans_after_delete(*, trigger: str) -> None:
    """Post-step (outside the deleting transaction, spec §6) after a
    ``corpus_files`` row is hard-deleted here: its claims already cascaded
    (``claims.corpus_file_id`` -> ``corpus_files.id`` ``ON DELETE CASCADE``),
    which can leave a subject with zero claims — sweep it and log the count,
    attributed to ``trigger``, exactly like the ingest run report does for
    the same sweep on its own write path.

    Skips entirely — no DB round trip at all — when the ``facts`` feature
    flag is off (the default), which is the vast majority of instances and
    of every existing collections test. When it IS on but the backend is
    still DuckDB, ``graph_repo()`` raises ``RequiresPostgresBackend``; that
    is swallowed here (not surfaced as a 501) because a DuckDB-backed
    instance can never have facts claims to begin with — this is routine
    file-delete housekeeping, not a caller-facing facts API call.

    ``grace_seconds=0``: unlike an `ingest_batch`-driven sweep (which
    defaults to `sweep_orphans()`'s own grace period — see its
    "Concurrency" section — because a concurrent pass may be mid-write on
    the very subject it just orphaned), THIS caller just deleted the file
    whose claim was the subject's only evidence itself; nothing else could
    be concurrently minting fresh evidence for the same subject, so the
    immediate-delete behavior an admin deleting a file expects is both safe
    and correct here.
    """
    from app.instance_config import graph_enabled

    if not graph_enabled():
        return
    try:
        from src.repositories import RequiresPostgresBackend, graph_repo

        result = graph_repo().sweep_orphans(grace_seconds=0)
    except RequiresPostgresBackend:
        return
    except Exception:
        logger.warning("facts orphan sweep failed after %s", trigger, exc_info=True)
        return
    deleted = result["deleted"]
    if deleted:
        logger.info("facts orphan sweep trigger=%s subjects_deleted=%d", trigger, deleted)
    if result["skipped"]:
        logger.info("facts orphan sweep trigger=%s skipped (concurrent sweep in progress)", trigger)


def _purge_facts_claims_for_replaced_file(file_id: str) -> int:
    """Drop a file's claims when its CONTENT is replaced in place (spec §6,
    "content changed"). Returns the number deleted (0 when facts is off).

    Why at replace time and not "on the next extraction": a claim's ``quote``
    is a verbatim span validated against THIS file's chunks at ingest (§8).
    The moment ``corpus_files.sha256`` moves, the bytes that span was checked
    against are gone — the old blob is refcount-deleted right below — so the
    claim is not merely stale, it is unverifiable. Nothing in the read path
    filters it: ``claims.file_sha256`` is written on every claim and compared
    by no query, and ``graph_pg.claims()`` joins ``corpus_files`` for the
    document's CURRENT name/path, so an old quote would be served under the
    new document's identity while its subject stays alive in ``search`` /
    ``neighbors``. Deferring to the producer's next replace-mode ingest also
    assumes a producer exists — a file replaced by hand through the UI has
    none, so "next ingest" can be never.

    Before #1655 this happened for free: a content change deleted the
    ``corpus_files`` row and the claims cascaded. Preserving the row id (the
    point of §6) must not also preserve evidence for deleted text.

    Same flag/backend tolerance as ``_sweep_facts_orphans_after_delete``:
    a no-op with zero DB round trips when the ``facts`` flag is off, and a
    DuckDB-backed instance can never have claims to begin with.
    """
    from app.instance_config import graph_enabled

    if not graph_enabled():
        return 0
    try:
        from src.repositories import RequiresPostgresBackend, graph_repo

        return graph_repo().delete_claims_for_file(file_id)
    except RequiresPostgresBackend:
        return 0
    except Exception:
        logger.warning("facts claim purge failed for replaced file %s", file_id, exc_info=True)
        return 0


def _restore_status_after_failed_purge(file_id: str, previous: dict) -> None:
    cf_repo = corpus_files_repo()
    current = cf_repo.get(file_id) or {}
    if current.get("processing_status") != "pending":
        return
    cf_repo.set_status(
        file_id, status=previous.get("processing_status") or "pending", detail=previous.get("processing_detail")
    )


def _purge_children_and_content(
    collection_id: str, row: dict, *, new_filename: str, defer_row_purge: bool = False
) -> int:
    """Purge the row's OWN chunks, derived tables and fact claims ahead of an
    in-place content update that reuses ``row``'s id — plus, for a row that
    is NOT staying a bundle across this update, its (non-existent in
    practice for a plain document, but walked defensively) children.

    A row that IS a bundle both BEFORE (``row``'s OLD filename) and AFTER
    (``new_filename``, the incoming upload's own name) this update is the
    deliberate exception: its zip-bundle children are left ALONE here.
    Reconciling them is ``ingest_bundle``'s own job — it matches each member
    to its existing row by ``(filename, sha256)`` and purges only the ones
    that actually changed or disappeared (``src/ingest/bundle.py``, "Prune
    children from a prior run"), which is what lets a routine re-upload of
    an N-member zip with one changed member keep the other N-1 members'
    rows, anchors and claims intact. Purging every child here unconditionally
    was the previous behavior, and it defeated that: the archive's OWN
    content-changed branch always fires on ANY member change (the zip's
    bytes differ), so every re-sync re-minted every member's id and
    cascaded every member's claims, not just the changed one's. The
    needs_processing reschedule below still runs ``ingest_bundle`` right
    after, so the members ARE reconciled — just narrowly, not by nuking the
    lot first.

    Deciding this from ``row``'s OLD filename ALONE (dropped after review) was
    its own bug: a zip re-uploaded, same identity, as a NON-zip (e.g.
    ``report.zip`` -> ``report.pdf``) skipped the children-walk (old name
    said bundle) while ``runner.ingest_file`` dispatches on the row's NEW
    ``file_type``/filename after ``update_in_place`` — so it never routes to
    ``ingest_bundle`` either (new name says pdf). The old members' rows,
    chunks, claims and anchors then survived FOREVER, attached to a row that
    is now a PDF — a visibility bug (a deleted document's content still
    readable), not untidiness. Requiring BOTH sides to still classify as
    ``bundle`` closes that: a type change away from ``bundle`` always takes
    the full children-purge path below, exactly like today's regular
    (non-bundle) row does.

    ``row`` itself, and its own blob, are left for the caller
    (``_upsert_corpus_file``): ``row`` still carries its OLD ``storage_path``
    at this point, so cleaning up that blob must happen AFTER
    ``update_in_place`` repoints the row at the new one — otherwise the row
    would still count as a live reference to its own old blob and the
    refcount check would wrongly skip deleting it.

    ``defer_row_purge`` withholds ONLY the row's own derived-table purge, for
    a caller that is going to re-ingest this same row and must therefore run
    purge-then-ingest as one ordered unit (see ``upload_files``). For a row
    with (real or defensively-walked) children, those child rows are still
    hard-deleted here, so the next ingest mints fresh child ids and fresh
    ``table_id``s — there is nothing for a later purge to collide with.

    Returns the number of fact claims purged for ``row`` itself (0 when the
    ``facts`` flag is off, which is the default) — the caller threads this
    into the upload response's purge signal (spec §8 coupled bug: a
    producer's ingest idempotence has no way to tell a purge happened
    without it).
    """
    cf_repo = corpus_files_repo()
    chunks_repo = corpus_chunks_repo()

    stays_bundle = classify(row.get("filename") or "") == "bundle" and classify(new_filename) == "bundle"

    children: list[dict] = []
    if not stays_bundle:
        stack = [row["id"]]
        while stack:
            for child in cf_repo.list_children(stack.pop()):
                children.append(child)
                stack.append(child["id"])

    child_blob_paths = {path for child in children if (path := child.get("storage_path"))}
    for child in children:
        after_commit(partial(_schedule_derived_purge, collection_id, child["id"]))
        chunks_repo.delete_for_file(child["id"])
        cf_repo.delete(child["id"])
        _delete_file_grants(child["id"])
    for blob in child_blob_paths:
        after_commit(partial(_delete_unreferenced_corpus_blob, collection_id, blob))

    if not defer_row_purge:
        after_commit(partial(_schedule_derived_purge, collection_id, row["id"]))
    from src.ingest.runner import keeps_text_vectors

    try:
        if keeps_text_vectors(new_filename):
            chunks_repo.park_vectors(row["id"])
        else:
            chunks_repo.clear_parked_vectors(row["id"])
    except Exception:
        logger.exception("could not keep the vectors of file_id=%s for its re-ingest", row["id"])
    chunks_repo.delete_for_file(row["id"])

    # Claims are derived from the content too, and the content is being
    # replaced — see `_purge_facts_claims_for_replaced_file`. The children
    # deleted above cascade THEIR claims away via the FK, so the orphan
    # sweep below covers both paths; it runs as its own step outside the
    # deleting work, exactly as `delete_file` does (spec §6). Once per
    # REPLACED file (not per uploaded file), and skipped entirely with the
    # facts flag off, which is the default.
    purged = _purge_facts_claims_for_replaced_file(row["id"])
    if purged or children:
        after_commit(partial(_sweep_facts_orphans_after_delete, trigger=f"replace_file:{row['id']}"))
    if purged:
        logger.info(
            "facts claims purged on content replace collection=%s file_id=%s claims=%d",
            collection_id,
            row["id"],
            purged,
        )
    return purged


def _delete_unreferenced_corpus_blob(collection_id: str, storage_path: str) -> None:
    if corpus_files_repo().count_by_storage_path(collection_id, storage_path) == 0:
        delete_corpus_file(storage_path)


def _sections_out_of_date(row: dict) -> bool:
    from src.ingest.markdown_sections import SECTION_VERSION

    if (row.get("file_type") or "").lower() not in ("md", "markdown"):
        return False
    detail = row.get("processing_detail")
    return isinstance(detail, dict) and detail.get("kind") == "document" and detail.get("sections") != SECTION_VERSION


def _ingest_incomplete(row: dict) -> bool:
    """True when a matched row's ingest never finished, so an unchanged-content
    re-upload should still (re-)schedule it.

    ``indexed`` is the ONLY status meaning "derived data is present and
    current" — the runner parks a row in ``rejected`` (extractor missing,
    ingest error), ``needs_review`` (extraction produced no chunks) or even
    ``pending`` (tier-2 image "awaiting vision (no model/key)") when the run
    did not produce usable output. Re-uploading the identical bytes is the
    obvious way a user retries such a file once the cause is fixed, so the
    content-hash short-circuit must not swallow it.

    A row genuinely mid-ingest (``processing``, not stale) is the one
    exception: leave it alone rather than race the in-flight run — the same
    rule ``reingest_file`` applies with its 409.

    A markdown document indexed before the current section version counts as
    incomplete too, so an unchanged resync cuts it into heading sections once.
    """
    status = row.get("processing_status") or "pending"
    if status == "indexed":
        return _sections_out_of_date(row)
    if status == "processing" and not _is_stale_processing(row):
        return False
    return True


def _record_corpus_file_event(
    *,
    corpus_id: str,
    file_id: str,
    change: str,
    name: str,
    path: str | None,
    source_stable_id: str | None = None,
) -> None:
    """Best-effort write to the observed-change log behind the SharePoint
    changes feed (``GET /api/admin/sharepoint/connections/{id}/changes``).

    PG-only (``src/repositories/corpus_file_events_pg.py``) — a DuckDB-backed
    instance raises ``RequiresPostgresBackend`` on EVERY call here, which
    this catches and swallows exactly like ``graph_ingest_runs``'s own
    best-effort report write (``app/api/graph.py::facts_ingest``): this row
    must never look like the upload/delete it describes failing.
    """
    try:
        corpus_file_events_repo().record(
            corpus_id=corpus_id,
            file_id=file_id,
            change=change,
            name=name,
            path=path,
            source_stable_id=source_stable_id,
        )
    except Exception:
        logger.debug(
            "corpus_file_events: failed to record %s for file_id=%s (upload/delete itself succeeded)",
            change,
            file_id,
            exc_info=True,
        )


def _resolve_source_stable_id(file_id: str) -> str | None:
    """Best-effort lookup of a file's crawler-anchor stable id, for the
    ``deleted`` event — read BEFORE the row (and its cascade-deleted
    ``corpus_file_sources`` mapping) is purged. Same DuckDB-safety concern as
    ``_record_corpus_file_event`` above: swallows ``RequiresPostgresBackend``
    rather than let a lookup that exists purely to enrich an event log block
    the delete it is describing."""
    try:
        row = corpus_file_sources_repo().get(file_id)
    except Exception:  # noqa: BLE001 — advisory lookup only
        return None
    return row.get("source_stable_id") if row else None


def _purge_file_row_with_event(collection_id: str, row: dict, *, source_stable_id: str | None) -> None:
    _purge_file_row(collection_id, row)
    _record_corpus_file_event(
        corpus_id=collection_id,
        file_id=row["id"],
        change="deleted",
        name=row.get("filename"),
        path=row.get("path"),
        source_stable_id=source_stable_id,
    )


def _hand_off_ingests(collection_id: str, file_ids: list[str]) -> None:
    from src.repositories import jobs_repo

    for fid in file_ids:
        jobs_repo().enqueue(
            "collections-purge",
            payload={"corpus_id": collection_id, "file_id": fid, "reingest_after_purge": True},
            idempotency_key=f"collections-purge:{collection_id}:{fid}",
        )


def _upsert_or_hand_off(
    pending: list[str], collection_id: str, upload: UploadFile, **fields: Any
) -> tuple[dict, bool, int] | None:
    try:
        return _upsert_corpus_file_serialized(collection_id, upload, **fields)
    except Exception:
        _hand_off_ingests(collection_id, pending)
        raise


def _upsert_corpus_file_serialized(
    collection_id: str, upload: UploadFile, *, rejected_detail: dict | None = None, **fields: Any
) -> tuple[dict, bool, int] | None:
    storage_path = fields.get("storage_path")
    with _collection_write_lease(collection_id), _corpus_file_write_lock:
        if file_corpora_repo().get(collection_id) is None:
            return None
        _refuse_source_managed_upload(collection_id)
        if storage_path and not Path(storage_path).exists():
            upload.file.seek(0)
            store_corpus_bytes(collection_id, fields["filename"], upload.file.read())
        file_id, needs_processing, claims_purged = _write_corpus_file(collection_id, **fields)
        cf_repo = corpus_files_repo()
        if rejected_detail is not None:
            cf_repo.set_status(file_id, status="rejected", detail=rejected_detail)
        return cf_repo.get(file_id), needs_processing, claims_purged


def _upsert_corpus_file(
    collection_id: str, *, managed_connection_id: str | None = None, **fields: Any
) -> tuple[str, bool, int]:
    with _collection_write_lease(collection_id, managed_connection_id):
        return _write_corpus_file(collection_id, **fields)


@contextmanager
def _collection_write_lease(collection_id: str, managed_connection_id: str | None = None) -> Iterator[None]:
    from src.repositories import document_reader_access_repo, use_pg

    if not use_pg():
        if managed_connection_id is not None:
            raise HTTPException(status_code=409, detail="collection_source_managed")
        yield
        return
    policies = document_reader_access_repo()
    with policies.collection_lock(collection_id, shared=True) as acquired:
        if not acquired or policies.reservation_for(collection_id) != managed_connection_id:
            raise HTTPException(status_code=409, detail="collection_source_managed")
        yield


def _record_storage_rejection(collection_id: str, filename: str, detail: object) -> dict | None:
    with _collection_write_lease(collection_id), _corpus_file_write_lock:
        if file_corpora_repo().get(collection_id) is None:
            return None
        _refuse_source_managed_upload(collection_id)
        files = corpus_files_repo()
        file_id = files.add(
            corpus_id=collection_id,
            filename=filename,
            sha256="",
            file_type=None,
            size_bytes=None,
            storage_path=None,
        )
        files.set_status(file_id, status="rejected", detail={"reason": f"storage_error:{detail}"})
        return files.get(file_id)


def _write_corpus_file(
    collection_id: str,
    *,
    path: str | None,
    stable_id: str | None,
    source_doc_id: str | None,
    source_sha256_meta: str | None,
    filename: str,
    sha256: str,
    file_type: str | None,
    size_bytes: int | None,
    storage_path: str | None,
    sources_repo: Any,
    defer_row_purge: bool = False,
    sp_origin: str | None = None,
) -> tuple[str, bool, int]:
    """Match-then-insert-or-update-in-place for one uploaded file.

    Match order (fact-graph-over-Collections design §6, "Prerequisite change
    to Collections"): ``(collection_id, stable_id)`` via
    ``corpus_file_sources`` first, then ``(collection_id, path)``. ANY match
    through this code path preserves the existing ``corpus_files.id`` —
    including a manual path re-upload of a file the crawler anchored, so a
    hand upload can no longer cascade a document's (future) claims away.

    An unchanged-``sha256`` match against an ``indexed`` row only refreshes
    ``filename``/``path``/``storage_path`` (rename/move) — chunks and
    ``processing_status`` are left untouched, skipping re-chunking entirely.
    An unchanged-``sha256`` match against a row whose ingest never completed
    (``rejected``/``needs_review``/``pending``/stale ``processing``) still
    resets to 'pending' and re-schedules ingestion, so a byte-identical
    re-upload is a working retry (see ``_ingest_incomplete``). A
    changed-``sha256`` match purges chunks/children and resets
    ``processing_status`` to 'pending' on the SAME row. No match inserts a
    new row.

    ``sources_repo`` is the already-resolved ``corpus_file_sources`` repo
    (``None`` when this request never supplied ``source_stable_ids`` at
    all — see ``upload_files``, which resolves it once up front so a
    DuckDB-backed instance fails clean with a 501 before any file is
    touched, never partway through a batch).

    Returns ``(file_id, needs_processing, claims_purged)`` — ``needs_processing``
    is False only for the unchanged-content short-circuit on an already-
    ``indexed`` row, so the caller knows whether to (re)schedule ingestion.
    ``claims_purged`` is the count `_purge_children_and_content` dropped for
    THIS row on a content change (0 otherwise, incl. when the ``facts`` flag
    is off) — the caller surfaces it in the upload response so a producer's
    ingest idempotence knows a re-ingest is genuinely needed, not merely
    "already shipped" (spec §8 coupled bug).
    """
    cf_repo = corpus_files_repo()

    existing = None
    if stable_id and sources_repo is not None:
        existing_id = sources_repo.resolve(collection_id, stable_id)
        if existing_id:
            existing = cf_repo.get(existing_id)
    if existing is None and path:
        existing = cf_repo.get_by_path(collection_id, path)

    claims_purged = 0
    if existing is not None:
        from src.ingest.runner import is_xlsx_file, xlsx_schema_detail

        file_id = existing["id"]
        content_changed = existing.get("sha256") != sha256
        old_blob = existing.get("storage_path")
        needs_processing = content_changed or _ingest_incomplete(existing)
        schemas = {}
        if needs_processing and is_xlsx_file(existing) and is_xlsx_file({"filename": filename, "file_type": file_type}):
            detail = _reingest_detail(existing, _derived_rows_for_file(collection_id, file_id))
            schemas = xlsx_schema_detail(detail)
        if content_changed:
            # A changed-content match purges + re-registers the SAME derived
            # table_id, so it is a re-ingest by another name: refuse it while
            # an admin's access policy is attached (#2147). Checked before the
            # purge, and only on the branch that actually purges — an
            # unchanged-content resync stays a no-op.
            _refuse_reingest_of_policied_file(collection_id, file_id)
            cf_repo.set_status(file_id, status="pending", detail=schemas or None)
            try:
                claims_purged = _purge_children_and_content(
                    collection_id, existing, new_filename=filename, defer_row_purge=defer_row_purge
                )
            except Exception:
                _restore_status_after_failed_purge(file_id, existing)
                raise
        cf_repo.update_in_place(
            file_id,
            filename=filename,
            sha256=sha256,
            file_type=file_type,
            size_bytes=size_bytes,
            storage_path=storage_path,
            path=path,
            sp_origin=sp_origin,
        )
        # Unchanged content skips re-chunking only when the row actually
        # REACHED a usable state; a failed/parked row is retried instead of
        # being stranded (see `_ingest_incomplete`). No purge for that case —
        # a row that never indexed has nothing to purge, and the ingest
        # itself is idempotent over chunks.
        if needs_processing:
            cf_repo.set_status(file_id, status="pending", detail=schemas or None)
        # The old blob is cleaned up whenever the row's storage_path moved,
        # not only when content changed: storage paths are content-addressed
        # as {sha256}{ext} with ext derived from the FILENAME, so an
        # extension-only rename keeps the sha yet allocates a new blob —
        # skipping cleanup there leaked the old file on disk (the replaced
        # delete+insert path cleaned unconditionally).
        if old_blob and old_blob != storage_path:
            after_commit(partial(_delete_unreferenced_corpus_blob, collection_id, old_blob))
    else:
        needs_processing = True  # brand new row always needs processing
        file_id = cf_repo.add(
            corpus_id=collection_id,
            filename=filename,
            sha256=sha256,
            file_type=file_type,
            size_bytes=size_bytes,
            storage_path=storage_path,
            path=path,
            sp_origin=sp_origin,
        )

    if stable_id and sources_repo is not None:
        sources_repo.upsert(
            corpus_file_id=file_id,
            corpus_id=collection_id,
            source_stable_id=stable_id,
            source_doc_id=source_doc_id,
            source_sha256=source_sha256_meta,
        )

    # Observed-change log (SharePoint changes feed) — the classification
    # below is exactly the decision this function already made above; only
    # the WRITE is new. No event for a byte-identical retry/resync (existing
    # row, unchanged content, unchanged filename/path) — nothing changed.
    if existing is None:
        change: str | None = "added"
    elif content_changed:
        change = "updated"
    elif existing.get("filename") != filename or existing.get("path") != path:
        change = "renamed"
    else:
        change = None
    if change is not None:
        _record_corpus_file_event(
            corpus_id=collection_id,
            file_id=file_id,
            change=change,
            name=filename,
            path=path,
            source_stable_id=stable_id,
        )

    return file_id, needs_processing, claims_purged


def _nth_field(values: list[str] | None, idx: int) -> str | None:
    """One positionally-paired form field for file ``idx``; blank -> None."""
    if not values or idx >= len(values) or not values[idx]:
        return None
    return values[idx].strip() or None


def _preflight_source_anchored_batch(
    collection_id: str,
    *,
    n_files: int,
    paths: list[str] | None,
    source_stable_ids: list[str] | None,
    sources_repo: Any,
    cf_repo: Any,
) -> None:
    """Resolve every file's TARGET row exactly as ``_upsert_corpus_file``
    will, before a single byte is stored, and refuse two collisions the
    per-key duplicate guards above cannot see.

    They cannot see them because both guards compare one key against itself,
    while the match is `stable_id` FIRST, then `path` — so the damage crosses
    the two key spaces:

    * **Cross-anchor collision.** File 1 carries `stable_id` S (anchored to
      row R); file 2 carries `path` P, which is R's own path. Both resolve to
      R and update it in place, so file 1's bytes are lost and the response
      returns R's id twice — the exact failure `duplicate_path_in_batch`
      exists to prevent, one key space over. Rejected with **400**
      ``duplicate_target_row_in_batch``.
    * **Re-path onto an occupied path.** A `stable_id` match resolves row R
      while the upload's `path` is already held by a DIFFERENT row; the
      unconditional ``UPDATE`` in ``update_in_place`` then violates the
      ``(corpus_id, path)`` unique index — an unhandled IntegrityError, i.e.
      a **500** after earlier files in the batch were already written.
      Rejected with **409** ``path_owned_by_another_file`` instead, naming
      the occupying row so a doc-sync client can act on it.

    Only runs for source-anchored batches: without `source_stable_ids` a
    file's only anchor is its path, two distinct paths can never resolve to
    one row, and `duplicate_path_in_batch` already covers the rest — which is
    what keeps the plain-`paths` flow byte-identical (and DuckDB untouched).

    Read-only and up front, so a rejected batch stores nothing. It is not a
    lock: a concurrent request could still take a path between this check and
    the write, which the unique index remains the backstop for.
    """
    seen_targets: dict[str, int] = {}
    for idx in range(n_files):
        stable_id = _nth_field(source_stable_ids, idx)
        path = _nth_field(paths, idx)

        target: str | None = None
        if stable_id:
            resolved = sources_repo.resolve(collection_id, stable_id)
            if resolved:
                target = resolved
                if path:
                    holder = cf_repo.get_by_path(collection_id, path)
                    if holder and holder["id"] != resolved:
                        raise HTTPException(
                            status_code=409,
                            detail=(
                                f"path_owned_by_another_file: '{path}' belongs to {holder['id']}, "
                                f"but source_stable_id '{stable_id}' resolves to {resolved}"
                            ),
                        )
        if target is None and path:
            row = cf_repo.get_by_path(collection_id, path)
            if row:
                target = row["id"]

        if target is not None:
            if target in seen_targets:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"duplicate_target_row_in_batch: files {seen_targets[target]} and {idx} "
                        f"both resolve to {target}"
                    ),
                )
            seen_targets[target] = idx


def _refuse_unreadable_upload_targets(
    collection_id: str,
    *,
    n_files: int,
    paths: list[str] | None,
    source_stable_ids: list[str] | None,
    sources_repo: Any,
    cf_repo: Any,
    scope: ReadScope,
) -> None:
    if not scope.sp_active:
        return
    for idx in range(n_files):
        stable_id = _nth_field(source_stable_ids, idx)
        path = _nth_field(paths, idx)
        candidates = []
        if stable_id and sources_repo is not None:
            candidates.append(sources_repo.resolve(collection_id, stable_id))
        if path:
            holder = cf_repo.get_by_path(collection_id, path)
            candidates.append(holder["id"] if holder else None)
        for file_id in candidates:
            if file_id is not None and not scope.sp_allows_file(file_id):
                raise HTTPException(status_code=404, detail="file_not_found")


def _prepare_upload_batch(
    collection_id: str,
    *,
    n_files: int,
    paths: list[str] | None,
    source_stable_ids: list[str] | None,
    user: dict,
) -> tuple[Any, Any, ReadScope]:
    sources_repo = corpus_file_sources_repo() if source_stable_ids is not None else None
    cf_repo = corpus_files_repo()
    scope = read_scope_for_request(user)
    _refuse_unreadable_upload_targets(
        collection_id,
        n_files=n_files,
        paths=paths,
        source_stable_ids=source_stable_ids,
        sources_repo=sources_repo,
        cf_repo=cf_repo,
        scope=scope,
    )
    if sources_repo is not None:
        _preflight_source_anchored_batch(
            collection_id,
            n_files=n_files,
            paths=paths,
            source_stable_ids=source_stable_ids,
            sources_repo=sources_repo,
            cf_repo=cf_repo,
        )
    return sources_repo, cf_repo, scope


def source_managing_connection(collection_id: str, *, fail_soft: bool = False) -> dict | None:
    """The source connection whose confirmed scope feeds ``collection_id``,
    or ``None`` for an ordinary collection.

    A collection referenced by any connection's ``config.scopes[]
    .collection_id`` gets its content from that source's in-process
    pipeline (crawl → convert → [anonymize] → ingest), so
    HTTP writes into it are refused — a hand-added file would pollute
    the mirrored corpus, and on an anonymize-marked scope it would bypass
    the anonymizer entirely (the facts-ingest declaration gate never sees
    plain file uploads). Derived from the scope reference on purpose, not
    from a column on the collection row: any connector that writes
    ``scopes[].collection_id`` (SharePoint today, future file sources alike)
    gets the protection with no schema change, and a collection orphaned by
    unticking its scope reverts to an ordinary editable collection, which is
    what makes the 409's "unselect the scope first" hint honest.

    The scan itself lives in ``src/collection_sources.py`` — the SAME
    interpreter that labels a collection's ``source`` on every read surface,
    so a scope shape one tolerates the other tolerates too, and the
    connection named in this 409 is the one the label names first. Several
    connections may feed one collection (a site split's siblings); the
    first in repository order is the one reported here.

    **Fail-closed.** When the connections table cannot be read, this raises
    a typed ``503 collection_source_unavailable`` instead of answering
    ``None``: ``None`` means "ordinary collection, writes allowed", and a
    transient repository failure must never unlock a mirrored (possibly
    anonymize-marked) corpus for hand uploads. The display side
    (``collection_source`` / ``collection_sources``) fails soft on purpose;
    this side must not (CWE-703; Devin Review on #2577).

    ``fail_soft=True`` is for a GET page that consults this only to choose
    which controls to draw (the Library's collection and file pages): there
    a repository failure answers ``None`` — the page renders without its
    source notice, and any write the user then attempts still meets the
    fail-closed default on the API. A mutation caller never passes it.
    """
    from src.ingest.document_source_access import reserved_connection_id

    try:
        managed_id = reserved_connection_id(collection_id)
        if managed_id is not None:
            return {"id": managed_id, "name": "Document source"}
        feeding = connections_for_collection(collection_id)
    except Exception as exc:  # any repository failure: refuse, never wave through
        if fail_soft:
            logger.warning(
                "source_managing_connection: could not read source connections for %s: %s", collection_id, exc
            )
            return None
        logger.exception("source_managing_connection: could not read source connections for %s", collection_id)
        raise HTTPException(
            status_code=503,
            detail={
                "error": "collection_source_unavailable",
                "message": (
                    "Could not determine whether this collection is managed by a source connection, "
                    "so the request was refused rather than treated as an ordinary collection. Retry shortly."
                ),
            },
        ) from exc
    return feeding[0] if feeding else None


def _refuse_managed_document_change(collection_id: str) -> None:
    from src.ingest.document_source_access import reserved_connection_id

    if reserved_connection_id(collection_id) is not None:
        raise HTTPException(status_code=409, detail="collection_source_managed")


def _require_uploadable_collection(collection_id: str) -> dict:
    corpus = file_corpora_repo().get(collection_id)
    if not corpus:
        raise HTTPException(status_code=404, detail="collection_not_found")
    _refuse_source_managed_upload(collection_id)
    return corpus


def _refuse_source_managed_upload(collection_id: str) -> None:
    managing = source_managing_connection(collection_id)
    if managing is not None:
        _refuse_source_managed(managing)


def _refuse_source_managed(connection: dict, *, operation: str = "upload") -> None:
    """Raise the typed 409 for a write into a source-managed collection.

    ``operation`` picks the sentence, not the contract: the ``error`` and
    ``connection`` keys are identical for every caller (clients branch on
    those), while the message names the write that was actually refused —
    "not manual upload" is the wrong explanation for a rename.
    """
    name = connection.get("name") or connection.get("id") or "a source connection"
    why = (
        (
            "Its name and description are derived from that source's scope, so an edit here "
            "would be silently reverted by the next sync."
        )
        if operation == "edit"
        else "Its content arrives through that source's pipeline, not manual upload."
    )
    message = (
        f"This collection is fed by the '{name}' source connection. {why} Unselect the "
        "scope in the connect wizard first if you really need to hand-manage it."
    )
    if operation == "move":
        message = f"Files synchronized by '{name}' stay in this Collection while the connection is active."
    raise HTTPException(
        status_code=409,
        detail={
            "error": "collection_source_managed",
            "connection": name,
            "message": message,
        },
    )


def _keep_upload_folder(collection_id: str) -> bool:
    return file_corpora_repo().keep_folder_if_not_single(collection_id)


@router.post("/{collection_id}/files", status_code=201)
async def upload_files(
    collection_id: str,
    background_tasks: BackgroundTasks,
    files: list[UploadFile] = File(...),
    paths: list[str] | None = Form(None),
    source_stable_ids: list[str] | None = Form(None),
    source_doc_ids: list[str] | None = Form(None),
    source_sha256s: list[str] | None = Form(None),
    document_dates: list[str] | None = Form(None),
    target_is_folder: bool = False,
    user=Depends(require_collection_edit("{collection_id}")),
):
    """Upload one or more files into a collection.

    Each file passes through the extension allowlist:

    * **tier1** (txt, pdf, docx, …) → content-addressed write +
      ``processing_status='pending'``.
    * **tier2** (png, jpg, gif, webp) → same write + ``'pending'``
      (vision/OCR ingestion deferred to Slice 5).
    * **bundle** (zip) → same write + ``'pending'``; the background task
      unpacks it and ingests every supported member as its own child row
      (``parent_file_id`` → the archive row).
    * **unsupported** (.dwg, .exe, …) → stored raw +
      ``processing_status='rejected'`` with ``processing_detail`` describing
      the reason. The *whole response* returns **422** when any file is
      rejected (all results are still returned so the caller sees which
      files succeeded and which were rejected).

    **Upsert:** an optional ``paths`` form field (repeated, paired positionally
    with ``files``) gives each file a caller-supplied logical identity. When a
    file with the same ``(collection_id, path)`` already exists, its row is
    updated IN PLACE (id preserved) — chunks/derived tables purged and
    ``processing_status`` reset only when the content actually changed;
    unchanged content against an ``indexed`` row just refreshes filename/path
    (a rename/move) and skips re-chunking entirely. Unchanged content against
    a row whose ingest never completed (``rejected``, ``needs_review``, or
    ``pending``) is treated as a **retry**: the row resets to ``pending`` and
    ingestion is re-scheduled, so re-uploading the same bytes after fixing
    the cause works without a separate ``…/reingest`` call. Files without a
    ``path`` keep the legacy plain-insert behavior. The update runs only
    after the replacement blob is safely stored, so a failed re-upload never
    destroys the existing file. When ``paths`` is supplied it MUST have
    exactly one entry per file (positional pairing), else the request is
    rejected with **400** — a short/misaligned list would silently assign
    paths to the wrong files; two files sharing a non-blank ``path`` in one
    batch are likewise rejected (**400** ``duplicate_path_in_batch``). The
    ``(corpus_id, path)`` invariant is also enforced by a unique index.

    **Source-anchored upsert (crawler sync):** ``source_stable_ids`` (+
    optional ``source_doc_ids``, ``source_sha256s``, ``document_dates``,
    each paired positionally with ``files`` exactly like ``paths``) lets a
    doc-sync client supply the producer's own delta key (e.g.
    ``graph:<driveItem-id>``). A match on ``(collection_id, source_stable_id)``
    is tried FIRST, before the ``path`` match — and, like a path match, ANY
    match preserves the row's id, including a manual (no-``source_stable_ids``)
    path re-upload of a file a crawler previously anchored, so a hand upload
    can no longer cascade a document's derived data away. Two files sharing a
    non-blank ``source_stable_id`` in one batch are rejected with **400**
    ``duplicate_source_stable_id_in_batch`` — the second would otherwise
    overwrite the first's row in place and silently drop its bytes — and a
    read-only pre-flight resolves every file's target row before anything is
    stored to catch the two collisions that cross the two key spaces: two
    files landing on the SAME existing row through different anchors (**400**
    ``duplicate_target_row_in_batch``) and a stable-id match whose ``path`` is
    already held by another row, which would otherwise violate the
    ``(corpus_id, path)`` unique index and 500 mid-batch (**409**
    ``path_owned_by_another_file``). The mapping table
    is Postgres-only: supplying ``source_stable_ids`` on a DuckDB-backed
    instance answers **501** before any file is touched; omitting the field
    keeps this endpoint byte-identical to the plain ``paths`` behavior above.
    ``document_dates`` is accepted and pairing-validated for forward
    compatibility with the doc-sync wire format but is not yet persisted
    here — it belongs to a claim, written by the (future) fact-ingest API.

    Returns a list of ``{file_id, filename, path, processing_status, …,
    claims_purged}`` for every uploaded file (in upload order).
    ``claims_purged`` (spec §8 coupled bug) is the count of fact-graph claims
    dropped for THIS file because its content changed in place (§6) — 0 for
    a brand-new file, an unchanged-content resync/rename, or when the
    ``facts`` feature flag is off. A producer that ingested claims for this
    file should treat a non-zero count as "re-ingest is needed", not
    "already shipped" — the purge and the producer's own idempotence
    otherwise disagree silently (live-verified: a rename recomputing a
    provenance header purged claims that were never re-sent).
    """
    corpus = await run_in_threadpool(_require_uploadable_collection, collection_id)

    # Positional pairing is only safe when the lists line up 1:1.
    if paths is not None and len(paths) != len(files):
        raise HTTPException(
            status_code=400,
            detail=f"paths_length_mismatch: {len(paths)} paths for {len(files)} files",
        )
    for field_name, values in (
        ("source_stable_ids", source_stable_ids),
        ("source_doc_ids", source_doc_ids),
        ("source_sha256s", source_sha256s),
        ("document_dates", document_dates),
    ):
        if values is not None and len(values) != len(files):
            raise HTTPException(
                status_code=400,
                detail=f"{field_name}_length_mismatch: {len(values)} entries for {len(files)} files",
            )

    # A duplicate non-blank path within the same batch would replace an
    # earlier file in this same request with a later one — the earlier
    # file's row (and blob) get purged by `_upsert_corpus_file` after its
    # `_file_out` entry and ingest task were already queued, so the response
    # would reference a file_id that no longer exists and schedule a no-op
    # ingest. Reject up front instead of silently dropping a file.
    if paths is not None:
        non_blank = [p.strip() for p in paths if p and p.strip()]
        if len(non_blank) != len(set(non_blank)):
            raise HTTPException(status_code=400, detail="duplicate_path_in_batch")

    # Same failure mode, one key up: `source_stable_id` is matched BEFORE
    # `path`, so two files in one batch sharing a stable id have the second
    # resolve to the first's row and update it in place — the first file's
    # bytes are gone (its blob is refcount-deleted) after its `_file_out`
    # entry and ingest task were already queued, and the response hands back
    # the same `file_id` twice. Reject up front, exactly like a duplicate
    # path. Deliberately BEFORE the PG-only repo resolution below, so a
    # malformed batch is rejected identically on either backend.
    if source_stable_ids is not None:
        non_blank_ids = [s.strip() for s in source_stable_ids if s and s.strip()]
        if len(non_blank_ids) != len(set(non_blank_ids)):
            raise HTTPException(status_code=400, detail="duplicate_source_stable_id_in_batch")

        # RESERVED SHAPE (security, not a format quirk): `cf_<hex>!<member
        # path>` is the shape ONLY `src.ingest.bundle._member_stable_id`
        # may mint. A caller-supplied `source_stable_id` on this shape would
        # resolve through the exact same stable-id-first match `_upsert_
        # corpus_file` uses for a real member (§6) — an unrelated file
        # re-uploaded under a member's own stable_id would silently replace
        # that member's content IN PLACE, bypassing `ingest_bundle` entirely,
        # while the archive's own children list and zip bytes on disk stay
        # unaware. The shape is visible to anyone with mere collection READ
        # access (`_file_out` returns both `corpus_files.id` and `filename`
        # for every listed row), so this is reachable by any caller who can
        # already see the archive plus WRITE to this endpoint — refused up
        # front, before any file is stored, same style as the duplicate
        # check above.
        reserved = sorted({s for s in non_blank_ids if is_reserved_member_stable_id(s)})
        if reserved:
            raise HTTPException(
                status_code=400,
                detail={"reason": "reserved_source_stable_id", "source_stable_ids": reserved},
            )

    # Resolve the (PG-only) source-mapping repo ONCE, up front, when this
    # request actually uses it — so a DuckDB-backed instance fails clean
    # with a 501 before any file is stored, never partway through a batch.
    # Omitting `source_stable_ids` entirely never touches this repo at all,
    # which is what keeps the plain-`paths` flow byte-identical on DuckDB.
    sources_repo, cf_repo, upload_scope = await run_in_threadpool(
        _prepare_upload_batch,
        collection_id,
        n_files=len(files),
        paths=paths,
        source_stable_ids=source_stable_ids,
        user=user,
    )

    # 2026-08-31 plan, Task 5: SharePoint source-ACL ingest gate — refuse a
    # batch carrying any file whose source path/item sits under an excluded
    # subtree, an excluded unique-permission file, or another collection's
    # active permission zone, BEFORE a single byte is stored. A strict no-op
    # for every non-SharePoint (or sharepoint-switch-off) collection.
    from connectors.sharepoint.ingest_gate import source_acl_index_for_collection, source_acl_refusal

    acl_index = await run_in_threadpool(source_acl_index_for_collection, collection_id)
    if acl_index is not None:
        acl_offenders = []
        for idx in range(len(files)):
            acl_path = _nth_field(paths, idx)
            acl_reason = source_acl_refusal(
                acl_index,
                path=acl_path,
                stable_id=_nth_field(source_stable_ids, idx),
            )
            if acl_reason:
                acl_offenders.append({"index": idx, "path": acl_path, "reason": acl_reason})
        if acl_offenders:
            log_safe(
                action="sharepoint_acl.ingest_rejected",
                resource=f"file_corpus:{collection_id}",
                params={"count": len(acl_offenders)},
                result="error",
                client_kind="api",
            )
            raise HTTPException(
                status_code=403,
                detail={"error": "source_acl_excluded_paths", "items": acl_offenders},
            )

    from app.roles import Role, role_enabled

    keep_folder_after_upload = False
    if target_is_folder and corpus.get("origin") in (None, "uploaded"):
        keep_folder_after_upload = not await run_in_threadpool(_keep_upload_folder, collection_id)

    results = []
    any_rejected = False
    collection_gone = False
    _to_ingest: list[str] = []

    for idx, upload in enumerate(files):
        fname = upload.filename or "unknown"
        tier = classify(fname)
        # Optional per-file logical identity for upsert, paired positionally
        # with `files`. Blank/missing → None (legacy plain-insert). Read via
        # the same helper the pre-flight above uses, so the target a batch is
        # validated against can never diverge from the one it writes.
        path = _nth_field(paths, idx)
        stable_id = _nth_field(source_stable_ids, idx)
        source_doc_id = _nth_field(source_doc_ids, idx)
        source_sha256_meta = _nth_field(source_sha256s, idx)
        # document_dates[idx] is validated for pairing above but not read
        # here — see the docstring's "Source-anchored upsert" paragraph.

        if tier is None:
            # Unsupported type — store raw bytes but record as rejected.
            # Per spec: we do store the bytes (content-addressed, same path)
            # and write a corpus_files row with status='rejected'.
            try:
                stored = await store_corpus_file(collection_id, fname, upload)
                storage_path = stored.storage_path
                sha = stored.sha256
                size = stored.size_bytes
                ext = stored.ext.lstrip(".")
            except HTTPException:
                # Oversize or empty — still record as rejected with no blob.
                storage_path = None
                sha = ""
                size = 0
                ext = fname.rsplit(".", 1)[-1] if "." in fname else ""

            # Upsert only when the blob was actually stored; a failed store
            # must not destroy an existing file, and its row carries no
            # path/source anchor.
            effective_path = path if storage_path is not None else None
            effective_stable_id = stable_id if storage_path is not None else None
            upserted = await run_in_threadpool(
                _upsert_or_hand_off,
                _to_ingest,
                collection_id,
                upload,
                rejected_detail={"reason": "unsupported_type", "filename": fname},
                path=effective_path,
                stable_id=effective_stable_id,
                source_doc_id=source_doc_id,
                source_sha256_meta=source_sha256_meta,
                filename=fname,
                sha256=sha,
                file_type=ext or None,
                size_bytes=size or None,
                storage_path=storage_path,
                sources_repo=sources_repo,
            )
            if upserted is None:
                collection_gone = True
                break
            row, _, claims_purged = upserted
            [file_out] = await run_in_threadpool(_files_out, [row], upload_scope)
            results.append({**file_out, "claims_purged": claims_purged})
            any_rejected = True

        else:
            # tier1 or tier2 — store and mark pending.
            try:
                stored = await store_corpus_file(collection_id, fname, upload)
            except HTTPException as exc:
                # Size cap or empty — treat as rejected so the rest of the
                # batch still processes.
                row = await run_in_threadpool(_record_storage_rejection, collection_id, fname, exc.detail)
                if row is None:
                    collection_gone = True
                    break
                [file_out] = await run_in_threadpool(_files_out, [row], upload_scope)
                results.append({**file_out, "claims_purged": 0})
                any_rejected = True
                continue

            # Match-then-insert-or-update-in-place. `needs_processing` is
            # False only for the unchanged-content short-circuit (rename/
            # move) — that row keeps whatever chunks/status it already had.
            upserted = await run_in_threadpool(
                _upsert_or_hand_off,
                _to_ingest,
                collection_id,
                upload,
                path=path,
                stable_id=stable_id,
                source_doc_id=source_doc_id,
                source_sha256_meta=source_sha256_meta,
                filename=fname,
                sha256=stored.sha256,
                file_type=stored.ext.lstrip(".") or None,
                size_bytes=stored.size_bytes,
                storage_path=stored.storage_path,
                sources_repo=sources_repo,
                defer_row_purge=True,
            )
            if upserted is None:
                collection_gone = True
                break
            row, needs_processing, claims_purged = upserted
            file_id = row["id"]
            [file_out] = await run_in_threadpool(_files_out, [row], upload_scope)
            results.append({**file_out, "claims_purged": claims_purged})
            if needs_processing:
                _to_ingest.append(file_id)
            logger.info(
                "corpus_file uploaded collection=%s file_id=%s sha=%s tier=%s",
                collection_id,
                file_id,
                stored.sha256[:12],
                tier,
            )

    if keep_folder_after_upload and results and not collection_gone:
        await run_in_threadpool(_keep_upload_folder, collection_id)

    # Kick off Tier-1 ingestion (tabular → registered DuckDB table; documents
    # → chunks). Rejected/unsupported files are not scheduled.
    if collection_gone:
        _to_ingest = [
            fid for fid in _to_ingest if (moved := cf_repo.get(fid)) and file_corpora_repo().get(moved["corpus_id"])
        ]

    if role_enabled(Role.WORKER):
        if _to_ingest:
            background_tasks.add_task(_ingest_files_then_rebuild, collection_id, _to_ingest)
    else:
        _hand_off_ingests(collection_id, _to_ingest)

    from fastapi.responses import JSONResponse

    if collection_gone:
        return JSONResponse(status_code=404, content={"detail": "collection_not_found"})

    if any_rejected:
        # Return 422 with full result list so clients know which files
        # succeeded and which were rejected.
        return JSONResponse(status_code=422, content=results)

    return results


@router.get("/{collection_id}/files", response_model=CollectionFileListOut)
def list_files(
    collection_id: str,
    limit: int = DEFAULT_FILE_LIST_LIMIT,
    offset: Annotated[int, Query(le=MAX_OFFSET)] = 0,
    q: str | None = None,
    status: str | None = None,
    order: str = "newest",
    user=Depends(require_collection_read("{collection_id}")),
    scope: ReadScope = Depends(get_read_scope),
):
    """List files in a collection (all processing statuses) — paginated,
    optionally filtered by filename/path substring (``q``) and/or exact
    ``processing_status`` (``status``), in ``order`` (``newest`` here by
    default — the dashboard's most useful default; see
    ``corpus_files_repo().list_for_corpus`` for the full set and its
    ``, id ASC`` tie-break).

    ``limit``/``offset`` are clamped, never rejected — see
    ``_clamp_file_list_limit``/``_clamp_file_list_offset``. A blank ``q`` or
    ``status`` (``?q=``, what every HTML form sends for an unset optional)
    means "no filter", exactly like the ``corpus_id`` handling in
    ``search_collections`` above.

    ``total`` is the row count AFTER the ``q``/``status`` filters and BEFORE
    ``limit``/``offset`` — the number of matches a caller paging through
    ``q`` can trust, not the collection's whole file count.
    """
    from src.chat_channels.guard_rail_gate import gate_data_tool

    gate_data_tool(
        user,
        "collection_files",
        {"collection_id": collection_id},
        description="The files of one collection this member can read.",
    )
    corpus = file_corpora_repo().get(collection_id)
    if not corpus:
        raise HTTPException(status_code=404, detail="collection_not_found")

    limit = _clamp_file_list_limit(limit)
    offset = _clamp_file_list_offset(offset)
    q = (q or "").strip() or None
    status = (status or "").strip() or None

    cf_repo = corpus_files_repo()
    total = cf_repo.count_for_corpus(collection_id, q=q, status=status, scope=scope)
    files = cf_repo.list_for_corpus(
        collection_id,
        limit=limit,
        offset=offset,
        q=q,
        status=status,
        order=order,
        scope=scope,
    )
    return {
        "files": _files_out(files, scope),
        "total": total,
        "limit": limit,
        "offset": offset,
    }


class MoveFileBody(BaseModel):
    target_collection_id: str = Field(min_length=1)
    target_is_folder: bool | None = None


def _undo_content_move(file_id: str, source_corpus_id: str, attempted_corpus_id: str, table_ids: list[str]) -> None:
    """Put a file's chunks (and claims) back under ``source_corpus_id``.

    Compensation for a move whose final file-row write failed after the
    denormalized rows had already been repointed — see ``move_file``.

    Conditional on ``attempted_corpus_id``: only rows still sitting under the
    target THIS attempt moved them to are reverted. An unconditional revert
    would be a race — a concurrent move of the same file that SUCCEEDED in
    the meantime would have its content dragged back to our source, leaving
    the winner's file row in one collection and its body in another, which is
    the leak this endpoint exists to close, recreated by the cleanup for it.

    Every failure here is logged and swallowed: the caller is already
    receiving the original error, and replacing it with a failure from the
    cleanup would hide what actually broke. A cleanup that fails leaves a
    split the log names in full (file, both collections) so it can be
    reconciled by hand; it is not silently reported as restored, because the
    request still fails.
    """
    try:
        corpus_chunks_repo().reassign_file_corpus(file_id, source_corpus_id, expected_corpus_id=attempted_corpus_id)
    except Exception as e:  # pragma: no cover - defensive
        logger.error(
            "move_file: INCONSISTENT — chunks for file_id=%s may still be under %s while the file row is in %s "
            "(restore failed: %s)",
            file_id,
            attempted_corpus_id,
            source_corpus_id,
            e,
        )
    try:
        from src.repositories import RequiresPostgresBackend, graph_repo

        graph_repo().reassign_file_corpus(file_id, source_corpus_id, expected_corpus_id=attempted_corpus_id)
    except RequiresPostgresBackend:
        pass
    except Exception as e:  # pragma: no cover - defensive
        logger.error(
            "move_file: INCONSISTENT — claims for file_id=%s may still be under %s while the file row is in %s "
            "(restore failed: %s)",
            file_id,
            attempted_corpus_id,
            source_corpus_id,
            e,
        )
    try:
        table_registry_repo().reassign_collection_tables(table_ids, attempted_corpus_id, source_corpus_id)
    except Exception as e:
        logger.error(
            "move_file: INCONSISTENT — derived tables %s of file_id=%s may still be under %s while the file row is "
            "in %s (restore failed: %s)",
            table_ids,
            file_id,
            attempted_corpus_id,
            source_corpus_id,
            e,
        )


def _emptied_source_may_be_retired(collection_id: str, user) -> bool:
    from app.auth.session_principal import PRINCIPAL_TYPES
    from connectors.sharepoint.drive_paths import connection_collection_ids
    from src.repositories import source_connections_repo

    if isinstance(user, PRINCIPAL_TYPES):
        return False
    source = file_corpora_repo().get(collection_id)
    if not source or source.get("origin") == FOLDER_ORIGIN or corpus_files_repo().list_for_corpus(collection_id):
        return False
    owner_id = source.get("created_by")
    if owner_id != user["id"] and not unrestricted_admin_reaches(user, owner_id):
        return False
    return not any(
        collection_id in connection_collection_ids(connection.get("config") or {})
        for connection in source_connections_repo().list()
    )


def _move_conflict(actual_corpus_id: str, user) -> HTTPException:
    detail = {
        "error": "move_conflict",
        "message": "The file was moved by someone else while this move was in progress.",
    }
    if isinstance(user, dict) and can_user_access_collection(user, actual_corpus_id):
        detail["collection_id"] = actual_corpus_id
    return HTTPException(status_code=409, detail=detail)


@router.post("/{collection_id}/files/{file_id}/move")
def move_file(
    collection_id: str,
    file_id: str,
    payload: MoveFileBody,
    user=Depends(require_collection_edit("{collection_id}")),
):
    """Move a file into another collection — the Library's drag-and-drop.

    Gated on BOTH ends: the path dependency proves access to the source, and
    the target is re-checked here (otherwise a caller could push a file into
    someone else's collection).

    When the source collection is left empty and the caller may delete it (its
    owner or an admin), it is soft-deleted and its grants are removed: a
    single-file artifact IS its file in the Library, so dragging that file into
    a folder must not strand an empty husk in the listing. For anyone else, and
    for a collection a source connection feeds, the empty collection stays.

    The file's body and its extracted facts move with it, so search and the
    fact graph follow the file into the target collection rather than
    continuing to answer under the one it left. A move either completes or
    leaves the file and its content together where they were; it never
    reports success having applied only part of that.

    Answers ``409 move_conflict`` when someone else moved the same file while
    this request was in flight. The response names the collection the file
    actually ended up in when the caller can reach it, so a client can
    re-target or refresh rather than retry blindly into the same race.
    """
    target_id = payload.target_collection_id
    if target_id == collection_id:
        raise HTTPException(status_code=400, detail="same_collection")

    row = corpus_files_repo().get(file_id)
    if not row or row.get("corpus_id") != collection_id:
        raise HTTPException(status_code=404, detail="file_not_found")
    _require_sp_readable_file(file_id, user)
    with _corpus_file_write_lock:
        return _move_file_serialized(
            collection_id, file_id, target_id, user, target_is_folder=payload.target_is_folder is True
        )


def _move_file_serialized(collection_id: str, file_id: str, target_id: str, user, *, target_is_folder: bool) -> dict:
    cf_repo = corpus_files_repo()
    fc_repo = file_corpora_repo()
    row = cf_repo.get(file_id)
    if row is None:
        raise HTTPException(status_code=404, detail="file_not_found")
    _require_sp_readable_file(file_id, user)
    if row.get("corpus_id") != collection_id:
        raise _move_conflict(row["corpus_id"], user)
    source = fc_repo.get(collection_id)
    if source is None:
        raise HTTPException(status_code=404, detail="file_not_found")
    if not can_user_edit_collection(user, collection_id):
        raise collection_edit_refusal(collection_id)

    _refuse_managed_document_change(collection_id)

    target = fc_repo.get(target_id)
    if not target:
        raise HTTPException(status_code=404, detail="target_not_found")
    if not can_user_access_collection(user, target_id):
        # 404, not 403 — same reason as everywhere else here: never confirm the
        # existence of a collection the caller can't reach.
        raise HTTPException(status_code=404, detail="target_not_found")
    if not can_user_edit_collection(user, target_id):
        raise collection_edit_refusal(target_id)

    managing_source = source_managing_connection(collection_id)
    if managing_source is not None and managing_source.get("source_type") == "confluence_service":
        _refuse_source_managed(managing_source, operation="move")
    with _collection_write_lease(target_id):
        return _move_checked_file(
            collection_id,
            file_id,
            target_id,
            user,
            row=row,
            source=source,
            target=target,
            target_is_folder=target_is_folder,
        )


def _move_checked_file(
    collection_id: str,
    file_id: str,
    target_id: str,
    user,
    *,
    row: dict,
    source: dict,
    target: dict,
    target_is_folder: bool,
) -> dict:
    cf_repo = corpus_files_repo()
    fc_repo = file_corpora_repo()
    managing = source_managing_connection(target_id)
    if managing is not None:
        _refuse_source_managed(managing)
    if fc_repo.get(target_id) is None:
        raise HTTPException(status_code=404, detail="target_not_found")

    from src.ingest.collection_rebuild import collection_rebuild_live, is_awaiting_rebuild

    if is_awaiting_rebuild(row) and collection_rebuild_live(collection_id):
        raise HTTPException(status_code=409, detail="file_indexing")
    if source.get("origin") in (None, "uploaded") and source_managing_connection(collection_id) is None:
        fc_repo.keep_folder_if_not_single(collection_id)
    keep_folder_after_move = (
        target_is_folder
        and target.get("origin") in (None, "uploaded")
        and not fc_repo.keep_folder_if_not_single(target_id)
    )

    derived_ids = [r["id"] for r in _derived_rows_for_file(collection_id, file_id)]

    # Two columns are denormalized from `corpus_files.corpus_id` and do not
    # follow the file on their own: `corpus_chunks.corpus_id` (what body
    # search scopes candidates on — `search_with_meta` → `search_candidates`)
    # and `claims.corpus_id` (what fact visibility is filtered on). A row left
    # behind does not merely file the content under the old collection in the
    # facets — it leaves it READABLE to the collection the file just left.
    #
    # Both are repointed BEFORE the file row moves, and the order is the
    # safety property, not a detail: these writes commit separately (distinct
    # repositories, and distinct connections on the frozen DuckDB backend), so
    # one can land without the other. Failing before the file row moves leaves
    # the file and its content together in the source — nothing stranded in a
    # collection the file has left, and the same request replays cleanly,
    # because the caller's source collection still owns the file. Doing it the
    # other way round would fail into exactly the leak this fixes, and into a
    # state where the retry 404s (the file no longer belongs to the source the
    # caller addressed).
    #
    # The chunk write is NOT best-effort: chunks exist on both app-state
    # backends, so a failure there is a real error, never a missing optional
    # feature.
    moved_chunks = corpus_chunks_repo().reassign_file_corpus(file_id, target_id)
    if moved_chunks:
        logger.info(
            "corpus_file move repointed %s chunk(s) file_id=%s to=%s",
            moved_chunks,
            file_id,
            target_id,
        )

    # Claims stay best-effort by design: the fact graph is Postgres-only and
    # optional, so an instance without it must still be able to move a file.
    try:
        from src.repositories import RequiresPostgresBackend, graph_repo

        moved_claims = graph_repo().reassign_file_corpus(file_id, target_id)
        if moved_claims:
            logger.info(
                "corpus_file move repointed %s claim(s) file_id=%s to=%s",
                moved_claims,
                file_id,
                target_id,
            )
    except RequiresPostgresBackend:
        pass  # no fact graph on this backend — nothing to repoint
    except Exception as e:
        logger.warning("move_file: could not repoint claims for %s: %s", file_id, e)

    try:
        moved_tables = table_registry_repo().reassign_collection_tables(derived_ids, collection_id, target_id)
    except Exception:
        _undo_content_move(file_id, collection_id, target_id, [])
        raise

    # The content is already under the target; the file row is the last write.
    # If it fails, put the content back rather than leaving the request's
    # visible effect half-applied: this direction is the benign one (the
    # caller has proven access to the target, and the retry works because the
    # source still owns the file), but it is still a split nobody asked for.
    # A compensation that itself fails is logged and never masks the original
    # error — the caller must see what actually broke.
    try:
        moved = cf_repo.move_to_corpus(file_id, target_id, expected_corpus_id=collection_id)
    except Exception:
        _undo_content_move(file_id, collection_id, target_id, moved_tables)
        raise
    if not moved:
        # Either the file is gone, or a CONCURRENT move of it committed while
        # we were repointing the content: both requests validated the same
        # source, so both got this far, and without the compare-and-set above
        # the later write would silently overwrite the earlier one while our
        # content sat at OUR target — the file in one collection, its body in
        # another. Put the content wherever the file actually is (which is the
        # winner's target, not the source it has already left), and say we
        # lost rather than report a success we did not achieve.
        current = cf_repo.get(file_id)
        if current is None:
            _undo_content_move(file_id, collection_id, target_id, moved_tables)
            raise HTTPException(status_code=404, detail="file_not_found")
        _undo_content_move(file_id, current["corpus_id"], target_id, moved_tables)
        logger.info(
            "corpus_file move lost a race file_id=%s wanted=%s actual=%s",
            file_id,
            target_id,
            current["corpus_id"],
        )
        raise _move_conflict(current["corpus_id"], user)

    if keep_folder_after_move:
        fc_repo.keep_folder_if_not_single(target_id)
    _relabel_moved_tables(moved_tables, collection_id, target_id)

    source_emptied = False
    try:
        if _emptied_source_may_be_retired(collection_id, user):
            from app.resource_types import ResourceType
            from src.repositories import resource_grants_repo

            if fc_repo.retire_if_empty(collection_id):
                source_emptied = True
                resource_grants_repo().delete_by_resource(ResourceType.COLLECTION.value, collection_id)
    except Exception as e:
        logger.warning("move_file: could not tidy empty source %s: %s", collection_id, e)

    logger.info(
        "corpus_file moved file_id=%s from=%s to=%s by=%s (source_emptied=%s)",
        file_id,
        collection_id,
        target_id,
        user.get("email"),
        source_emptied,
    )
    return {
        "file_id": file_id,
        "collection_id": target_id,
        "source_collection_id": collection_id,
        "source_emptied": source_emptied,
    }


@router.delete("/{collection_id}/files/{file_id}", status_code=204)
def delete_file(
    collection_id: str,
    file_id: str,
    user=Depends(require_collection_edit("{collection_id}")),
):
    """Delete a file from a collection.

    Removes the blob from disk (best-effort) and the ``corpus_files`` row.
    """
    cf_repo = corpus_files_repo()
    row = cf_repo.get(file_id)
    if not row or row.get("corpus_id") != collection_id:
        raise HTTPException(status_code=404, detail="file_not_found")
    _require_sp_readable_file(file_id, user)
    _refuse_managed_document_change(collection_id)
    # Read BEFORE the purge cascades corpus_file_sources' own mapping row away.
    source_stable_id = _resolve_source_stable_id(file_id)
    with _corpus_file_write_lock:
        row = cf_repo.get(file_id)
        if not row or row.get("corpus_id") != collection_id:
            raise HTTPException(status_code=404, detail="file_not_found")
        _purge_file_row(collection_id, row)
    _record_corpus_file_event(
        corpus_id=collection_id,
        file_id=file_id,
        change="deleted",
        name=row.get("filename"),
        path=row.get("path"),
        source_stable_id=source_stable_id,
    )
    logger.info(
        "corpus_file deleted file_id=%s collection=%s by=%s",
        file_id,
        collection_id,
        user.get("id") if isinstance(user, dict) else "?",
    )
    _sweep_facts_orphans_after_delete(trigger=f"delete_file:{file_id}")


def _is_stale_processing(row: dict) -> bool:
    """True if a ``processing`` row's ``updated_at`` predates the staleness
    threshold — i.e. likely crash-abandoned rather than a live in-flight run.

    ``updated_at`` may come back as a datetime (naive from DuckDB, tz-aware
    from Postgres) or, defensively, as a string — normalise to an aware UTC
    datetime before comparing (mirrors the idiom in
    ``app/api/bq_metadata_refresh.py`` / ``app/auth/pat_resolver.py``).
    """
    updated_at = row.get("updated_at")
    if updated_at is None:
        return True  # no timestamp to trust — don't block recovery on it
    if isinstance(updated_at, str):
        updated_at = datetime.fromisoformat(updated_at)
    if updated_at.tzinfo is None:
        updated_at = updated_at.replace(tzinfo=UTC)
    cutoff = datetime.now(UTC) - timedelta(minutes=REINGEST_STALE_PROCESSING_MINUTES)
    if updated_at >= cutoff:
        return False
    from src.ingest.collection_rebuild import collection_rebuild_live, is_awaiting_rebuild

    return not (is_awaiting_rebuild(row) and collection_rebuild_live(row["corpus_id"]))


@router.post("/{collection_id}/files/{file_id}/reingest", status_code=202)
def reingest_file(
    collection_id: str,
    file_id: str,
    background_tasks: BackgroundTasks,
    user=Depends(require_collection_edit("{collection_id}")),
):
    """Re-run ingestion for one file (after a fix, a new extractor, or a
    pre-status-honesty backfill).

    Returns 202 with the pending row. A tabular file stays ``processing``
    until the collection rebuild makes its table queryable. Excel tables keep
    their existing column types during re-ingest. If an Excel replacement
    contains an incompatible value, the previous table stays queryable.
    Other tabular files purge the old table before re-ingest.

    Worker-role process (single-box ``all``) → purge runs inline, then
    ``ingest_file`` is scheduled as a FastAPI BackgroundTask — unchanged from
    before this endpoint existed on role-split deployments, since purge always
    completes first.

    Process WITHOUT the worker role (role-split ``api`` replica) → purge and
    re-ingest must run as ONE ordered unit on the worker plane, not decoupled:
    an enqueued purge job racing an in-process ``ingest_file`` BackgroundTask
    could have the purge land *after* the re-ingest completes and delete the
    freshly rebuilt table (same deterministic ``table_id``). So a single
    ``collections-purge`` job is enqueued with ``reingest_after_purge=True``;
    the worker handler purges, then calls ``ingest_file`` — always in that
    order, in one job.
    """
    cf_repo = corpus_files_repo()
    row = cf_repo.get(file_id)
    if not row or row.get("corpus_id") != collection_id:
        raise HTTPException(status_code=404, detail="file_not_found")
    _require_sp_readable_file(file_id, user)
    _refuse_managed_document_change(collection_id)

    # Reject while a run is already in flight so two near-simultaneous
    # requests (second admin tab, direct API caller) don't schedule racing
    # ingest_file executions interleaving chunk deletes/writes. Narrow-window
    # guard, not a lock — a true simultaneous pair can still slip through
    # (accepted; ingest sets 'processing' as its first step). Excludes rows
    # that have been 'processing' for longer than the staleness threshold —
    # BackgroundTasks aren't durable, so a crash mid-ingest would otherwise
    # leave the row permanently stuck and permanently un-reingestable.
    if row.get("processing_status") == "processing" and not _is_stale_processing(row):
        raise HTTPException(status_code=409, detail="reingest_in_progress")

    from app.roles import Role, role_enabled
    from src.ingest.runner import is_xlsx_file, mark_reingest_requested

    with _corpus_file_write_lock:
        row = cf_repo.get(file_id)
        if not row or row.get("corpus_id") != collection_id or file_corpora_repo().get(collection_id) is None:
            raise HTTPException(status_code=404, detail="file_not_found")
        if row.get("processing_status") == "processing" and not _is_stale_processing(row):
            raise HTTPException(status_code=409, detail="reingest_in_progress")
        _refuse_reingest_of_policied_file(collection_id, file_id)
        if role_enabled(Role.WORKER):
            mark_reingest_requested(file_id, row.get("processing_detail"))
            try:
                if not is_xlsx_file(row):
                    _purge_derived_tabular_row_for_file(collection_id, file_id, rebuild=False)
            except Exception:
                _restore_status_after_failed_purge(file_id, row)
                from src.ingest.collection_rebuild import schedule_collection_rebuild

                schedule_collection_rebuild(collection_id)
                raise

            background_tasks.add_task(_ingest_files_then_rebuild, collection_id, [file_id])
        else:
            from src.repositories import jobs_repo

            pending_detail = mark_reingest_requested(file_id, row.get("processing_detail"))
            try:
                jobs_repo().enqueue(
                    "collections-purge",
                    payload={"corpus_id": collection_id, "file_id": file_id, "reingest_after_purge": True},
                    idempotency_key=f"collections-purge:{collection_id}:{file_id}",
                )
            except Exception:
                current = cf_repo.get(file_id) or {}
                if current.get("processing_status") == "pending" and current.get("processing_detail") == pending_detail:
                    cf_repo.set_status(
                        file_id, status=row.get("processing_status") or "pending", detail=row.get("processing_detail")
                    )
                raise
        current = cf_repo.get(file_id)

    if current is None:
        raise HTTPException(status_code=404, detail="file_not_found")
    return _files_out([current], read_scope_for_request(user))[0]


# ---------------------------------------------------------------------------
# Preview — "what IS this file?" without a download
# ---------------------------------------------------------------------------

# Formats the browser can render itself, served as the real bytes. Deliberately
# a CLOSED map, not "everything that isn't text": uploads accept `html` (and a
# bundle can carry anything), and serving attacker-authored HTML/SVG inline
# from our own origin is stored XSS against every viewer of the collection.
# Anything absent here is previewed as TEXT or not at all — never streamed
# inline with a type the browser will execute.
_PREVIEW_INLINE_MEDIA: dict[str, str] = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "webp": "image/webp",
    "pdf": "application/pdf",
}

# Extensions whose stored bytes ARE the text. Everything else that is not in
# `_PREVIEW_INLINE_MEDIA` (docx, xlsx, pptx, parquet, epub, zip …) previews
# through the text ingestion already extracted into `corpus_chunks`, which is
# the only text that exists for those formats. `html` lands here on purpose:
# shown as source, in a `<pre>`, never rendered.
_PREVIEW_TEXTUAL_EXTS: frozenset[str] = frozenset(
    {"txt", "md", "csv", "tsv", "json", "jsonl", "html", "rtf", "eml", "log", "yaml", "yml"}
)

# A preview is a glance, not the file: cap what we read off disk AND what we
# return per call, so a 100 MiB CSV can't turn a modal into a 100 MiB
# response. The per-call cap is a PAGE, though, not a wall: `offset` / `limit`
# walk the text and the response carries `next_offset` / `total_chars`, so a
# non-browser reader (`agnes collections cat`, the `collection_file_read` MCP
# tool) reaches the rest one context-sized page at a time. Before that,
# `_extracted_text` stopped joining chunks at the cap and NO surface could
# reach a long file's remainder — an agent asked to summarise a long deck read
# the first third and had to guess search terms for the rest.
_PREVIEW_READ_MAX_BYTES = 512 * 1024
_PREVIEW_MAX_CHARS = 20_000


def _clamp_preview_offset(offset: int) -> int:
    """Clamp to ``>= 0`` — silently, never a 422, same reasoning as the
    file-list clamps above: a paging client builds these itself."""
    return max(0, offset)


def _clamp_preview_limit(limit: int) -> int:
    """Clamp to ``1.._PREVIEW_MAX_CHARS``: the per-call cap is the endpoint's
    guarantee to the context window, whatever a caller asks for."""
    return max(1, min(limit, _PREVIEW_MAX_CHARS))


def _text_page(text: str, offset: int, limit: int, *, continues_beyond: bool = False) -> dict:
    """One page of ``text`` plus the fields a paging reader chains on.

    ``next_offset`` is where the next call starts — ``None`` when this page
    reaches the end of ``text``. ``truncated`` keeps its original meaning,
    "this response is not the end of the text", which is why it is ALSO true
    on the last page when ``continues_beyond`` says the source holds more
    than ``text`` does (the textual branch's byte window): the caller then
    sees ``truncated: true`` with no ``next_offset`` — an honest "the file
    goes on, but not through here" rather than a prefix passed off as the
    whole. ``total_chars`` counts what is reachable through this endpoint.
    """
    total = len(text)
    page = text[offset : offset + limit]
    end = offset + len(page)
    next_offset = end if end < total else None
    return {
        "text": page,
        "offset": offset,
        "next_offset": next_offset,
        "total_chars": total,
        "truncated": next_offset is not None or continues_beyond,
    }


_MATCH_LEAD_CHARS = 1500
_HEADING_LINE = re.compile(r"^#{1,6}\s", re.MULTILINE)
_FIND_MAX_CHARS = 400


_LOCATE_WINDOW_CHARS = 65536


def _locate(text: str, find: str | None) -> tuple[int, int] | None:
    words = re.findall(r"\S+", find or "")
    if not words:
        return None
    first = re.compile(re.escape(words[0]), re.IGNORECASE)
    pattern = re.compile(r"\s+".join(re.escape(word) for word in words), re.IGNORECASE)
    for window in range(0, len(text), _LOCATE_WINDOW_CHARS):
        limit = window + _LOCATE_WINDOW_CHARS
        for candidate in first.finditer(text, window, limit + len(words[0])):
            if candidate.start() >= limit:
                break
            hit = pattern.match(text, candidate.start())
            if hit:
                return hit.start(), hit.end()
    return None


def _utf16(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _lead_in(text: str, start: int, lead: int) -> int:
    floor = max(0, start - lead)
    heading = None
    for found in _HEADING_LINE.finditer(text, floor, start):
        heading = found.start()
    if heading is not None:
        return heading
    gap = text.rfind("\n\n", floor, start)
    if gap >= 0:
        earlier = text.rfind("\n\n", floor, gap)
        return (earlier if earlier >= 0 else gap) + 2
    if floor == 0:
        return 0
    line = text.find("\n", floor, start)
    return line + 1 if line >= 0 else floor


def _page_around(text: str, offset: int, limit: int, find: str | None, *, continues_beyond: bool = False) -> dict:
    found = _locate(text, find)
    if found is None:
        return _text_page(text, offset, limit, continues_beyond=continues_beyond)
    start, end = found
    offset = _lead_in(text, start, min(_MATCH_LEAD_CHARS, limit // 3))
    page = _text_page(text, offset, limit, continues_beyond=continues_beyond)
    shown = page["text"]
    if start - offset >= len(shown):
        return page
    before = _utf16(shown[: start - offset])
    page["match"] = {"start": before, "end": before + _utf16(shown[start - offset : end - offset])}
    return page


def _document_text_visible(caller: Any, collection_id: str) -> bool:
    """Whether ``caller`` may read a TIERED collection's document TEXT — raw
    bytes, the text preview, and chunk-backed search snippets — as opposed to
    the collection's mere reachability, which this predicate never touches.

    Fail-toward-redacted stand-in for the parent spec's O5 per-audience
    *document* derivations (§4.4, §8.4): until N-variant document text
    exists, a tiered scope's document text is visible only to the caller
    holding its most-privileged (top) audience class — or an admin, matching
    this module's existing god-mode idiom (``is_user_admin``) — never to a
    caller holding a lower class or none. A non-tiered collection
    (``top_class_for`` returns ``None``) is always visible: plain collections
    are unaffected by this predicate, byte for byte.
    """
    from src.audience_classes import text_withheld_collection_ids

    return collection_id not in text_withheld_collection_ids(caller, [collection_id])


def _require_sp_readable_file(file_id: str, user: dict, *, revision: str | None = None) -> None:
    if not read_scope_for_request(user).sp_allows_file(file_id, revision=revision):
        raise HTTPException(status_code=404, detail="file_not_found")


def _readable_file_or_404(collection_id: str, file_id: str, user: dict) -> dict:
    row = _collection_or_grant_file_or_404(collection_id, file_id, user)
    _require_sp_readable_file(file_id, user, revision=row.get("sha256"))
    turn_marks.note_file_revisions([(file_id, row["sha256"])])
    return row


def _collection_or_grant_file_or_404(collection_id: str, file_id: str, user: dict) -> dict:
    """The file's row, if this caller may read it — else 404.

    Mirrors the per-file access rule the web detail page uses: the parent
    collection's access (admin / owner / group grant) OR a grant on the file
    itself, so a file shared *out* of a folder stays previewable by the person
    it was shared with. 404 (never 403) for missing AND for no-access, matching
    the rest of this module so the URL space can't be probed.
    """
    from app.auth.session_principal import PRINCIPAL_TYPES
    from app.resource_types import ResourceType

    if not file_corpora_repo().get(collection_id):
        raise HTTPException(status_code=404, detail="file_not_found")
    row = corpus_files_repo().get(file_id)
    if not row or row.get("corpus_id") != collection_id:
        raise HTTPException(status_code=404, detail="file_not_found")

    if isinstance(user, PRINCIPAL_TYPES):
        # A co-session / agent-session caller is not a user dict: its authority
        # IS its intersection — no admin short-circuit, and the per-file grant
        # below never widens it (that would hand an agent a file its scope
        # doesn't name). Fail-closed when the type isn't in the intersection.
        from src.rbac import get_accessible_ids

        allowed = get_accessible_ids(user, ResourceType.COLLECTION.value) or frozenset()
        if collection_id in allowed:
            return row
        raise HTTPException(status_code=404, detail="file_not_found")

    if can_user_access_collection(user, collection_id):
        return row

    from src.repositories import resource_grants_repo

    try:
        granted = set(resource_grants_repo().list_resource_ids_for_user(user["id"], ResourceType.CORPUS_FILE.value))
    except Exception:  # pragma: no cover - grant lookup is best-effort
        granted = set()
    if file_id in granted:
        return row
    raise HTTPException(status_code=404, detail="file_not_found")


def _blob_path_or_none(row: dict):
    """Resolve a row's blob to a real file inside the corpus storage root.

    `storage_path` is written by ``store_corpus_file`` (never by a caller), but
    it is still a filesystem path read out of the database: realpath-contain it
    under ``${DATA_DIR}/file_corpora`` so a bad row can never make this
    endpoint serve, say, ``/etc/passwd``.

    Returns ``None`` when there is no readable blob — a row can legitimately
    carry no path (an oversize or empty upload is recorded ``rejected`` with
    ``storage_path=None`` but still keeps the extension derived from its
    filename), and a path can outlive its bytes. Callers decide whether that is
    fatal: serving raw bytes has nothing to send, but a *preview* still has the
    extracted text and the status sentence to fall back on.
    """
    from pathlib import Path

    from src.db import _get_data_dir

    raw = row.get("storage_path")
    if not raw:
        return None
    root = (_get_data_dir() / "file_corpora").resolve()
    path = Path(raw).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        return None
    return path


def _blob_path_or_404(row: dict):
    """``_blob_path_or_none`` for the callers that cannot degrade gracefully."""
    path = _blob_path_or_none(row)
    if path is None:
        raise HTTPException(status_code=404, detail="file_blob_missing")
    return path


def _no_text_reason(row: dict) -> str:
    """Why this file has no text to show, in a sentence worth relaying.

    Shared by the two branches that can come up empty: a format with no
    extractable text, and an image/PDF whose ingest has not produced chunks
    yet. Non-browser readers (`agnes collections cat`, the
    ``collection_file_read`` MCP tool) print this instead of inventing an
    explanation — "not indexed yet" and "rejected" are very different
    answers to "why can't I read this?".
    """
    status = row.get("processing_status") or "pending"
    return {
        "pending": "This file hasn't been indexed yet — its text preview appears once ingestion runs.",
        "processing": "Indexing is running — its text preview appears when it finishes.",
        "rejected": "This file was rejected during ingestion, so there is no text to preview.",
        "needs_review": "This file needs review before its text can be previewed.",
    }.get(status, "No preview is available for this format.")


# The shortest shared edge `_join_chunks` treats as the chunker's overlap
# window rather than a coincidence. Two element-based chunks (which never
# overlap by construction) would have to end and begin with the same 40+
# characters to be merged wrongly.
_CHUNK_OVERLAP_MIN_MATCH = 40


def _join_chunks(texts: list[str]) -> str:
    """Assemble one file's chunk texts into a faithful document.

    ``src.ingest.chunking`` windows a text into fixed-size pieces that each
    keep the last ``_OVERLAP_CHARS`` characters of the previous one, so a
    verbatim join repeats every boundary passage once — a whole-file read
    of a long document was about an eighth duplicate text. When a chunk's
    head is exactly the previous chunk's tail (at least
    ``_CHUNK_OVERLAP_MIN_MATCH`` characters), the shared part is dropped
    and the two are joined seamlessly, which is what the source looked
    like. Chunks that share no edge — element-based chunks, where each
    element is windowed on its own — are joined with a blank line, as
    before. A piece shorter than the threshold is never merged; a tiny
    trailing window can therefore still repeat, which is the safe side.

    The probe never looks further back than ``_OVERLAP_CHARS``: the chunker
    overlaps by exactly that much, so a longer shared edge is not the
    window but the document repeating itself (a table of identical rows,
    a footer on every slide), and merging it would delete real content.
    Within the window the longest match is the overlap itself, give or
    take the whitespace ``strip`` removed at the seam.
    """
    from src.ingest.chunking import _OVERLAP_CHARS

    groups: list[list[str]] = []
    tail = ""
    for raw in texts:
        text = (raw or "").strip()
        if not text:
            continue
        if groups:
            prev = tail
            head = text[:_CHUNK_OVERLAP_MIN_MATCH]
            shared = 0
            if len(head) == _CHUNK_OVERLAP_MIN_MATCH:
                probe = min(len(prev), len(text), _OVERLAP_CHARS)
                pos = prev.find(head, len(prev) - probe)
                while pos != -1:
                    candidate = len(prev) - pos
                    if candidate <= len(text) and prev.endswith(text[:candidate]):
                        shared = candidate
                        break
                    pos = prev.find(head, pos + 1)
            if shared:
                groups[-1].append(text[shared:])
                tail = (tail + text[shared:])[-_OVERLAP_CHARS:]
                continue
        groups.append([text])
        tail = text[-_OVERLAP_CHARS:]
    return "\n\n".join("".join(group) for group in groups)


def _extracted_text(file_id: str) -> str:
    """Joined chunk text for a file — the only text a docx/xlsx/pdf-scan has.

    The WHOLE file: chunks come back ``ORDER BY ordinal`` and every one is
    joined (overlap-aware, see ``_join_chunks``). This used to stop at
    ``_PREVIEW_MAX_CHARS``, which left chunk 21 onward unreachable through
    any surface — the cap belongs to the page the endpoint returns, not to
    the text it pages over. Only the text column is read: a page never
    needs the embeddings ``list_for_file`` would haul along.
    """
    return _join_chunks(corpus_chunks_repo().list_text_for_file(file_id))


def _read_head(path, size: int) -> bytes:
    with path.open("rb") as fh:
        return fh.read(size)


def _chunk_window_for(user, collection_id: str, file_id: str, sha256: str, chunk_id: str) -> list[dict]:
    scope = read_scope_for_request(user).widened_by_file_grant(collection_id)
    return corpus_chunks_repo().chunk_window(scope, collection_id, file_id, sha256, chunk_id)


@router.get("/{collection_id}/files/{file_id}/preview")
async def preview_file(
    collection_id: str,
    file_id: str,
    offset: Annotated[int, Query(le=MAX_OFFSET)] = 0,
    limit: int = _PREVIEW_MAX_CHARS,
    find: Annotated[str | None, Query(max_length=_FIND_MAX_CHARS)] = None,
    user=Depends(get_current_user),
    chunk_id: Annotated[str | None, Query(min_length=1, max_length=128)] = None,
):
    """What to show for this file, and how — the modal's single fetch.

    Returns a `kind` the client renders directly:

    * ``image`` / ``pdf`` — fetch ``raw_url`` and let the browser draw it.
    * ``text`` — ``text`` holds the preview (source for textual uploads, the
      ingested text for formats whose bytes aren't readable), ``truncated``
      says this response is not the end of the text.
    * ``none`` — nothing to show yet; ``reason`` says why, in the words the
      modal shows the caller.

    Pass ``chunk_id`` from a search result to read the matching chunk with its
    previous and next chunks in this file. The ``chunks`` field identifies
    them in order. In this mode pagination describes only that window.

    The text is paged. ``offset`` (characters, default ``0``) and ``limit``
    (default and maximum ``_PREVIEW_MAX_CHARS``; both clamped, never a 422)
    select one page; the response echoes the ``offset`` it used and adds
    ``next_offset`` (``null`` when the page reaches the end) and
    ``total_chars``. A caller wanting the whole file chains
    ``offset=next_offset`` until it is ``null``. The modal sends no
    parameters and gets the first page, exactly as before. For a textual
    upload the text is what fits in ``_PREVIEW_READ_MAX_BYTES`` of the
    file: ``total_chars`` counts that window and, when the file continues
    past it, the last page is still ``truncated: true`` with no
    ``next_offset`` — the byte cap is reported, never hidden by paging.

    ``find`` (optional, a search hit's passage) moves the page to where that
    passage first appears, matching case- and whitespace-insensitively, and
    adds ``match`` (``start``/``end`` within this page's ``text``). A passage
    that is not in the text leaves the page exactly as without it.

    Deliberately one endpoint for every format: the client should not have to
    know which extensions are streamable, which are text and which are only
    previewable once ingestion has run.
    """
    from src.chat_channels.guard_rail_gate import gate_data_tool

    await run_in_threadpool(
        gate_data_tool,
        user,
        "collection_file_preview",
        {"collection_id": collection_id},
        description="The content of one file in a collection this member can read.",
    )
    offset = _clamp_preview_offset(offset)
    limit = _clamp_preview_limit(limit)
    row = await run_in_threadpool(_readable_file_or_404, collection_id, file_id, user)
    ext = (row.get("file_type") or "").lower()
    base = {
        "file_id": file_id,
        "collection_id": collection_id,
        "filename": row.get("filename"),
        "file_type": ext or None,
        "size_bytes": row.get("size_bytes"),
        "raw_url": None,
        "text": None,
        "truncated": False,
        "offset": offset,
        "next_offset": None,
        "total_chars": 0,
        "source": None,
        "reason": None,
    }

    if not await run_in_threadpool(_document_text_visible, user, collection_id):
        # Tiered collection, caller below the top audience class (or in
        # none): the same "no text preview available" shape a not-yet-
        # indexed file gets — no new error vocabulary, no 403 oracle.
        return {**base, "kind": "none", "reason": _no_text_reason(row)}

    if chunk_id is not None:
        chunks = await run_in_threadpool(_chunk_window_for, user, collection_id, file_id, row["sha256"], chunk_id)
        if not chunks:
            raise HTTPException(status_code=404, detail="chunk_not_found")
        text = _join_chunks([part["text"] or "" for part in chunks])
        return {
            **base,
            **_text_page(text, offset, limit),
            "kind": "text",
            "source": "chunk",
            "chunk_id": chunk_id,
            "chunks": [{key: part[key] for key in ("chunk_id", "ordinal", "section_path")} for part in chunks],
        }

    if ext in _PREVIEW_INLINE_MEDIA:
        # A present blob is still the normal case, and a *text-less* inline
        # medium with no bytes must keep 404ing — a broken <img> in the modal
        # is worse than an honest error, which is why this check was here.
        #
        # But the 404 used to come first unconditionally, and that trade-off
        # stopped being symmetric once non-browser readers existed: `agnes
        # collections cat` and the `collection_file_read` MCP tool cannot draw
        # anything, so for a PDF whose bytes are gone but whose ingested text
        # is sitting in `corpus_chunks` they reported a hard error instead of
        # the answer. The textual branch below already degrades in exactly
        # this situation. So: degrade when there IS text, 404 when there is
        # not. `raw_url` is withheld in the degraded case rather than pointing
        # at an endpoint that would 404 — that is what keeps the modal from
        # rendering the broken embed this check exists to prevent.
        # (Devin Review on this PR.)
        media_blob = await run_in_threadpool(_blob_path_or_none, row)
        media_text = await run_in_threadpool(_extracted_text, file_id)
        if media_blob is None and not media_text:
            await run_in_threadpool(_blob_path_or_404, row)
        # The modal draws these from `raw_url` and ignores `text` — but a
        # non-browser reader (`agnes collections cat`, the
        # `collection_file_read` MCP tool) cannot draw anything, and a PDF
        # usually DOES have ingested text. Returning here before the
        # `_extracted_text` branch below made "what is in this PDF?" answer
        # "no text preview is available" while the text sat in corpus_chunks.
        # Attaching it costs the modal one unused field and keeps `kind`
        # (its actual switch) untouched.
        #
        # …untouched EXCEPT when the bytes are gone. `kind` is what the modal
        # switches on (`file_preview.js`), not `raw_url`: `kind: "pdf"` builds
        # an <iframe> and assigns the URL unconditionally, so withholding the
        # URL alone left it pointing at `null` — a blank frame with no error
        # handler, which is the broken embed the 404 existed to prevent, now
        # reached by a different route. (`kind: "image"` degrades better, its
        # <img> has an onerror, but it still throws the text away.) So the
        # degraded case reports what it actually has: `kind: "text"`, which
        # renders the extracted text and the "extracted during indexing" note
        # the textual branch already uses. One server-side decision rather
        # than a second one in the client, so the CLI and MCP readers see the
        # same shape. (Devin Review on this PR, twice.)
        if media_blob is None:
            return {
                **base,
                "kind": "text",
                **(await run_in_threadpool(_page_around, media_text, offset, limit, find)),
                "source": "extracted",
            }
        page = await run_in_threadpool(_page_around, media_text, offset, limit, find)
        return {
            **base,
            "kind": "image" if ext != "pdf" else "pdf",
            "raw_url": f"/api/collections/{collection_id}/files/{file_id}/raw",
            **page,
            # `null` only when the medium has NO text (the modal's contract);
            # an empty page of a medium that has text is an offset past the
            # end, and `""` lets a paging reader tell the two apart.
            "text": page["text"] if media_text else None,
            "source": "extracted" if media_text else None,
            # A text-less image/PDF must still say why: a bare `text: null`
            # gives a non-browser caller nothing to relay.
            "reason": None if media_text else _no_text_reason(row),
        }

    # Textual formats read their own bytes when they have them. A missing blob
    # is NOT fatal here: an oversize or empty upload is recorded `rejected` with
    # storage_path=None yet keeps the extension from its filename, so 404ing
    # would render the modal's generic "could not be loaded" for exactly the
    # rows whose status sentence ("rejected during ingestion…") is the useful
    # answer — and would throw away extracted text that is already in the DB.
    # Fall through to the same two outcomes every non-textual format gets.
    # Inline media above keeps its 404: there, a broken <img> is worse.
    path = await run_in_threadpool(_blob_path_or_none, row) if ext in _PREVIEW_TEXTUAL_EXTS else None
    if path is not None:
        data = await run_in_threadpool(_read_head, path, _PREVIEW_READ_MAX_BYTES + 1)
        clipped = len(data) > _PREVIEW_READ_MAX_BYTES
        text = data[:_PREVIEW_READ_MAX_BYTES].decode("utf-8", errors="replace")
        page = await run_in_threadpool(_page_around, text, offset, limit, find, continues_beyond=clipped)
        if find and "match" not in page:
            extracted = await run_in_threadpool(_extracted_text, file_id)
            if extracted:
                indexed = await run_in_threadpool(_page_around, extracted, offset, limit, find)
                if "match" in indexed:
                    return {**base, "kind": "text", **indexed, "source": "extracted"}
        return {**base, "kind": "text", **page, "source": "file"}

    text = await run_in_threadpool(_extracted_text, file_id)
    if text:
        return {
            **base,
            "kind": "text",
            **(await run_in_threadpool(_page_around, text, offset, limit, find)),
            "source": "extracted",
        }

    return {**base, "kind": "none", "reason": _no_text_reason(row)}


@router.get("/{collection_id}/files/{file_id}/raw")
def raw_file(
    collection_id: str,
    file_id: str,
    download: bool = False,
    user=Depends(get_current_user),
):
    """Serve a file's original stored bytes.

    Images and PDF are returned inline so the preview modal can draw them;
    every other format, and any file requested with ``download=true``, is
    returned as an attachment. Both carry ``nosniff``, and the media type
    comes from the extension with active content (HTML, SVG, XML) pinned to
    ``application/octet-stream``, never from anything the uploader controls.
    Same access check as the preview: an unreadable file, or a tiered
    collection's text for a caller below its top class, is a 404.
    """
    from app.api.chat_session_files import _attachment_headers, _download_media_type
    from app.file_response import DisconnectAwareFileResponse

    row = _readable_file_or_404(collection_id, file_id, user)
    if not _document_text_visible(user, collection_id):
        raise HTTPException(status_code=404, detail="file_not_found")
    ext = (row.get("file_type") or "").lower()
    path = _blob_path_or_404(row)
    display_name = row.get("filename") or "file"
    inline_media = _PREVIEW_INLINE_MEDIA.get(ext)
    from src.ingest.document_source_access import reserved_connection_id

    managed = reserved_connection_id(collection_id) is not None
    if inline_media and not download:
        return DisconnectAwareFileResponse(
            path=str(path),
            media_type=inline_media,
            headers={
                "Content-Disposition": f'inline; filename="{_safe_download_name(row)}"',
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "private, no-store" if managed else "private, max-age=60",
                "X-Frame-Options": "SAMEORIGIN",
                "Content-Security-Policy": "frame-ancestors 'self'; object-src 'none'; base-uri 'none'",
            },
        )
    return DisconnectAwareFileResponse(
        path=str(path),
        media_type=inline_media or _download_media_type(display_name),
        headers=_attachment_headers(display_name),
    )


_PUBLISHABLE_EXTS = ("html", "htm", "md", "markdown")


class PublishFileBody(BaseModel):
    title: str | None = None
    visibility: str | None = None
    design_system: str | None = None
    content_system: str | None = None
    writing_style: str | None = None


@router.post(
    "/{collection_id}/files/{file_id}/publish",
    status_code=201,
    response_model=ArtifactOut,
    response_model_exclude_unset=True,
)
def publish_collection_file(
    collection_id: str,
    file_id: str,
    body: PublishFileBody,
    request: Request,
    user=Depends(get_current_user),
) -> dict:
    """Publish a Library file as an Artifact -- the file detail page's
    "Publish" action (spec section 13, 19) for ``.html``/``.md`` files.

    Reuses the SAME read gate and blob resolution as ``preview_file`` /
    ``raw_file`` above: this is a third consumer of a collection file's
    bytes, not a new access path.

    A plain ``def``: it awaits nothing, and the artifact publish does
    blocking database and object-store I/O, so FastAPI must run it in the
    thread pool, never on the event loop (review #9 / round 2, R6).
    """
    from app.api.artifacts import _service, _translate
    from app.artifacts.access import human_id
    from app.instance_config import artifacts_config, artifacts_limits
    from src.artifacts.errors import ArtifactError

    row = _readable_file_or_404(collection_id, file_id, user)
    _refuse_managed_document_change(collection_id)
    if not _document_text_visible(user, collection_id):
        # Same 404 shape a non-readable file gets elsewhere in this module.
        raise HTTPException(status_code=404, detail="file_not_found")
    ext = (row.get("file_type") or "").lower()
    if ext not in _PUBLISHABLE_EXTS:
        raise HTTPException(
            status_code=415,
            detail=f"'.{ext or 'unknown'}' cannot be published -- only .html/.htm/.md/.markdown.",
        )
    path = _blob_path_or_404(row)
    max_bytes = artifacts_limits()["max_html_bytes"]
    if path.stat().st_size > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=(
                f"File exceeds the {max_bytes / 1048576:g} MiB artifacts limit; split the document, "
                "or ask an admin to raise artifacts.limits.max_html_bytes in /admin/server-config."
            ),
        )
    text = path.read_bytes().decode("utf-8", errors="replace")
    content = {"html": text} if ext in ("html", "htm") else {"markdown": text}

    if not (isinstance(user, dict) and user.get("id")):
        raise HTTPException(status_code=403, detail="Publishing requires a personal user account.")
    from app.auth.critical_actions import require_person_ok_to_publish

    require_person_ok_to_publish(request, user, body.visibility, resource=f"collection_file:{file_id}")

    cfg = artifacts_config()
    svc = _service()
    try:
        pub = svc.create(
            actor={"id": user["id"]},
            title=body.title or row.get("filename"),
            content=content,
            visibility=body.visibility or cfg["default_visibility"],
            instance_audience="shared",
            reader_menu=cfg["reader_menu_default"],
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
        params={
            "source": "collection_file",
            "collection_id": collection_id,
            "file_id": file_id,
            "visibility": pub["visibility"],
        },
    )
    return pub


def _safe_download_name(row: dict) -> str:
    """Quote-free, path-free filename for a Content-Disposition header."""
    from pathlib import Path

    name = Path(row.get("filename") or "file").name
    return re.sub(r"[^A-Za-z0-9._ -]", "_", name) or "file"
