from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from src.sharepoint_access.graph_ingest import has_managed_document_collections

from connectors.sharepoint.document_dates import document_date
from connectors.sharepoint.facts_exclusions import (
    collection_ids_for,
    excluded_path_filter,
    modified_before,
    resolve_extract_since,
)
from connectors.sharepoint.facts_ledger import is_current_version, is_up_to_date
from connectors.sharepoint.facts_ontology import ontology_vocabulary, render_ontology
from connectors.sharepoint.facts_pass_limits import facts_reread_cost_estimate

if TYPE_CHECKING:
    from src.sharepoint_access.scope import ReadScope

logger = logging.getLogger(__name__)


def count_pending_documents(
    connection_id: str, *, reread: bool = False, doc_ids: Optional[Sequence[str]] = None
) -> int:
    pending, older_version = facts_document_counts(connection_id, doc_ids=doc_ids)
    return pending + older_version if reread or doc_ids else pending


def facts_document_counts(connection_id: str, *, doc_ids: Optional[Sequence[str]] = None) -> Tuple[int, int]:
    """``(pending, older_version)``: how many of ``connection_id``'s indexed, source-anchored documents
    still need a facts-extraction attempt — cheap enough for a status page
    to call on every poll: unlike :func:`run_facts_extraction` /
    :func:`_plan_documents`, this never reads a document's BODY text (no
    garbled/tabular classification, no truncation), only ``corpus_files``'
    own columns and the facts state, so it is safe to call for a
    connection with tens of thousands of documents without materializing
    any of their content.

    A document counts as pending when it is indexed, source-anchored, and
    its ``docs_state`` entry is EITHER missing, ``"batch-submitted"`` (a
    prior batch pass never finished collecting it), OR ``"done"`` under a
    stale ``sha256`` (needs re-extraction). A document already ``"done"`` at
    its CURRENT content counts as ``older_version`` when its model or prompt
    fingerprint differs, and is read again only by a re-read an admin starts.
    One permanently skipped/failed (:data:`_TERMINAL_SKIP_STATUSES`) does not
    count — :func:`_plan_documents` would only re-derive the identical
    verdict on the next pass.

    Known gap: a skip/failure recorded before the file's content last
    changed is UNDER-counted here — that state keeps no ``sha256`` at
    skip time to detect the drift. This is not a new gap: a future pass's
    OWN planner has no cheaper way to close it either — it always
    re-reads the text and re-derives the verdict, correcting the state
    once it does; this function just never pays that read to find out.

    Returns zeros for an unknown/non-sharepoint connection or an instance
    with no ontology — the same "nothing to extract" verdict
    :func:`run_facts_extraction` would reach, without raising: this is a
    read-only status helper, never a trigger path.

    Bounded cost (TCRD-296 gap #72): the candidate set (indexed,
    source-anchored files across this connection's collections) is fetched
    in ONE query (:meth:`~src.repositories.corpus_file_sources_pg
    .CorpusFileSourcesPgRepository.pending_extraction_candidates`) — this
    used to be a ``list_for_corpus`` call per collection plus a per-file
    ``get()`` lookup, O(N) round trips against a connection's whole corpus
    (282k on the connection that surfaced the regression). Only the final
    ``docs_state``-vs-candidate decision (no joinable table backs the
    ledger, which is a JSON blob) still runs in Python, over that single
    already-narrow result set.
    """
    from src.facts.collection_scope import collection_id_of, requires_reader_scope
    from src.repositories import corpus_file_sources_repo, source_connections_repo

    collection_id = collection_id_of(connection_id)
    if collection_id is not None:
        if requires_reader_scope(collection_id):
            return 0, 0
        return count_candidates(
            connection_id,
            lambda: corpus_file_sources_repo().pending_extraction_candidates([collection_id], source_anchored=False),
        )
    connection = source_connections_repo().get(connection_id)
    if connection is None or connection.get("source_type") != "sharepoint":
        return 0, 0

    fetch_rows = _candidate_source(connection)
    if fetch_rows is None:
        return 0, 0
    wanted = {str(d) for d in doc_ids} if doc_ids else None
    since = None if wanted is not None else resolve_extract_since(connection)
    return count_candidates(connection_id, fetch_rows, wanted=wanted, since=since)


def _candidate_source(connection: Dict[str, Any]) -> Optional[Callable[[], Sequence[Dict[str, Any]]]]:
    from src.repositories import corpus_file_sources_repo, use_pg

    corpus_ids = collection_ids_for(connection)
    if use_pg() and has_managed_document_collections(set(corpus_ids)):
        return None
    return lambda: corpus_file_sources_repo().pending_extraction_candidates(
        corpus_ids, **excluded_path_filter(connection)
    )


def count_candidates(
    ledger_key: str,
    fetch_rows: Callable[[], Sequence[Dict[str, Any]]],
    *,
    wanted: Optional[set] = None,
    since: Any = None,
) -> Tuple[int, int]:
    from connectors.sharepoint.facts_extraction import (
        _TERMINAL_SKIP_STATUSES,
        _model,
        _ontology_models,
        load_state,
    )

    ontology_models = _ontology_models()
    if not ontology_models:
        return 0, 0

    from connectors.sharepoint.facts_prompt import (
        attribute_detail_enabled,
        prompt_fingerprint,
        resolve_extraction_prompt,
        system_prompt_in_force,
    )

    prompt_text, _prompt_origin = resolve_extraction_prompt()
    system_prompt = system_prompt_in_force(
        prompt_text, render_ontology(ontology_models, attribute_detail=attribute_detail_enabled())
    )
    fingerprint = prompt_fingerprint(system_prompt)
    model = _model()

    state = load_state(ledger_key)
    docs_state: Dict[str, Any] = state["docs"]

    pending = 0
    older_version = 0
    for row in fetch_rows():
        if wanted is not None and str(row.get("source_doc_id")) not in wanted:
            continue
        if modified_before(row.get("source_modified_at"), since):
            continue
        file_id = str(row["file_id"])
        entry = docs_state.get(file_id)
        if isinstance(entry, dict) and entry.get("status") in _TERMINAL_SKIP_STATUSES:
            continue
        sha256 = str(row.get("sha256") or "")
        dated = document_date(row.get("path"), row.get("filename"), row.get("source_modified_at"))
        if not is_up_to_date(entry, sha256=sha256, model=model, fingerprint=fingerprint, document_date=dated):
            pending += 1
        elif not is_current_version(entry, model=model, fingerprint=fingerprint):
            older_version += 1
    return pending, older_version


def count_read_documents(scope: Optional["ReadScope"] = None) -> int:
    from connectors.sharepoint.facts_extraction import load_state
    from src.repositories import corpus_files_repo, source_connections_repo

    restricted = scope is not None and (scope.sp_active or scope.accessible_collection_ids is not None)

    read = 0
    for connection in source_connections_repo().list(source_type="sharepoint"):
        fetch_rows = _candidate_source(connection)
        if fetch_rows is None:
            continue
        docs_state: Dict[str, Any] = load_state(str(connection["id"]))["docs"]
        if not docs_state:
            continue
        since = resolve_extract_since(connection)
        matched: List[str] = []
        for row in fetch_rows():
            entry = docs_state.get(str(row["file_id"]))
            if (
                isinstance(entry, dict)
                and entry.get("status") in ("done", "empty_reply")
                and entry.get("extracted_sha") == str(row.get("sha256") or "")
                and not modified_before(row.get("source_modified_at"), since)
            ):
                matched.append(str(row["file_id"]))
        if restricted and matched:
            listed = corpus_files_repo().list_for_corpora(collection_ids_for(connection), scope=scope)
            readable = {str(row["id"]) for rows in listed.values() for row in rows}
            matched = [file_id for file_id in matched if file_id in readable]
        read += len(matched)
    return read


def reread_notice(*, types_before: Optional[set] = None) -> Optional[Dict[str, Any]]:
    try:
        from src.repositories import source_connections_repo

        documents = 0
        for connection in source_connections_repo().list(source_type="sharepoint"):
            documents += facts_document_counts(str(connection["id"]))[1]
        new_types = sorted(ontology_type_names() - types_before) if types_before is not None else []
    except Exception:  # noqa: BLE001 - a notice never fails the edit it describes
        logger.warning("facts extraction: could not work out the re-read notice", exc_info=True)
        return None
    if not documents:
        return None
    cost = facts_reread_cost_estimate(documents)
    were = f"{documents:,} document was" if documents == 1 else f"{documents:,} documents were"
    new_types_text = f" Not read for the new types: {', '.join(new_types)}." if new_types else ""
    return {
        "documents": documents,
        "new_types": new_types,
        **cost,
        "message": (
            f"{were} extracted under an older model, prompt or ontology.{new_types_text} New and changed "
            "documents use this version. These change only when an admin starts a re-read. A document the model "
            "found nothing in is not among them: the next normal pass reads it again."
        ),
    }


def ontology_type_names() -> set:
    from connectors.sharepoint.facts_extraction import _ontology_models

    node_types, edge_types = ontology_vocabulary(_ontology_models())
    return node_types | edge_types
