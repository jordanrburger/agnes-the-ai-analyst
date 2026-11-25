from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Sequence
from dataclasses import astuple, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import sqlalchemy as sa
from pydantic import ValidationError

from src.db_pg import bounded_statements
from src.ingest.exhaustive import (
    MAX_DOCUMENT_CHARS,
    MAX_DOCUMENTS,
    MAX_SNAPSHOT_CHARS,
    EvidenceDocument,
    EvidenceSnapshot,
    ExhaustiveQuery,
    ExhaustiveResult,
    execute_exhaustive_query,
    validate_exhaustive_collections,
)
from src.source_links import safe_source_url

if TYPE_CHECKING:
    from src.sharepoint_access.scope import ReadScope

_QUERY_BUDGET_MS = 12_000
_SHA = re.compile(r"[0-9a-f]{64}")
_TEXT_TYPES = {"md", "markdown", "txt", "text/plain", "text/markdown"}


@dataclass(frozen=True)
class _Entry:
    collection_id: str
    file_id: str
    sha256: str
    status: str
    file_type: str
    size: int
    storage_path: str
    source_url: str | None
    evidence_sha256: str | None
    evidence_bytes: int
    filename: str | None
    source_revision: tuple[str | None, ...]
    proof_required: bool
    reviewed_manifest_sha256: str | None


class _Unavailable(Exception):
    pass


def _manifest(principal: Any, ids: tuple[str, ...], managed_only: bool) -> tuple[_Entry, ...]:
    from app.auth.access import can_access_session, can_user_access_collection
    from app.auth.session_principal import PRINCIPAL_TYPES, Principal
    from app.resource_types import ResourceType
    from src.audience_classes import text_withheld_collection_ids
    from src.db_pg import get_engine
    from src.ingest.document_source_config import reviewed_manifest_digest
    from src.repositories import document_reader_access_repo
    from src.sharepoint_access.scope import merge_params, read_scope_for_request

    scope = read_scope_for_request(principal)
    managed = set(ids) if managed_only else document_reader_access_repo().reserved_collection_ids().intersection(ids)
    for collection_id in ids:
        if isinstance(principal, PRINCIPAL_TYPES):
            allowed = can_access_session(cast(Principal, principal), ResourceType.COLLECTION.value, collection_id)
        else:
            allowed = can_user_access_collection(principal, collection_id)
        if not allowed or not scope.can_read_corpus(collection_id):
            raise _Unavailable
        if collection_id in managed and not scope.managed_snapshot_complete(collection_id):
            raise _Unavailable
    if text_withheld_collection_ids(principal, ids):
        raise _Unavailable
    readable = scope.readable_files("f")
    sources = scope.readable_file_sources("s")
    statement = sa.text(
        "SELECT c.id, f.id, f.sha256, f.processing_status, f.file_type, f.size_bytes, f.storage_path, "
        "s.source_url, w.evidence_sha256, COALESCE(octet_length(w.payload), 0), "
        "f.filename, f.path, s.source_stable_id, s.source_doc_id, s.source_sha256, s.source_modified_at::text, "
        "dsc.connection_id "
        f"FROM file_corpora c LEFT JOIN {readable.text} ON f.corpus_id = c.id "
        f"LEFT JOIN {sources.text} ON s.corpus_file_id = f.id AND s.corpus_id = c.id "
        "LEFT JOIN document_reader_workbooks w ON w.file_id = f.id AND w.prepared_sha256 = f.sha256 "
        "LEFT JOIN document_source_collections dsc ON dsc.collection_id = c.id "
        "WHERE c.id = ANY(:ex_ids) AND c.deleted_at IS NULL ORDER BY c.id, f.id LIMIT :ex_limit"
    )
    with get_engine().connect() as conn:
        rows = conn.execute(
            statement,
            {**merge_params(readable, sources), "ex_ids": list(ids), "ex_limit": MAX_DOCUMENTS + len(ids) + 1},
        )
        records = rows.all()
    if set(ids) != {r[0] for r in records}:
        raise _Unavailable
    reviewed_digests = {
        connection: reviewed_manifest_digest(connection) for connection in {r[16] for r in records if r[16]}
    }
    entries = tuple(
        _Entry(
            r[0],
            r[1],
            r[2],
            r[3],
            r[4] or "",
            r[5] if r[5] is not None else -1,
            r[6] or "",
            safe_source_url(r[7]),
            r[8],
            r[9],
            r[10],
            tuple(r[11:16]),
            r[0] in managed,
            reviewed_digests.get(r[16]),
        )
        for r in records
        if r[1] is not None
    )
    if (
        len(entries) > MAX_DOCUMENTS
        or any(
            entry.status != "indexed"
            or not _SHA.fullmatch(entry.sha256)
            or entry.file_type.lower() not in _TEXT_TYPES
            or not 0 < entry.size <= MAX_DOCUMENT_CHARS * 4
            for entry in entries
        )
        or sum(entry.size for entry in entries) > MAX_SNAPSHOT_CHARS * 4
        or sum(entry.evidence_bytes for entry in entries) > MAX_SNAPSHOT_CHARS
    ):
        raise _Unavailable
    return entries


def _read(entry: _Entry, scope: ReadScope | None) -> EvidenceDocument:
    from src.db import _get_data_dir

    root = (_get_data_dir() / "file_corpora").resolve()
    path = Path(entry.storage_path).resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file() or path.stem != entry.sha256:
        raise _Unavailable
    if path.stat().st_size != entry.size:
        raise _Unavailable
    with path.open("rb") as stream:
        data = stream.read(entry.size + 1)
    if len(data) != entry.size or hashlib.sha256(data).hexdigest() != entry.sha256:
        raise _Unavailable
    text = data.decode("utf-8-sig")
    if len(text) > MAX_DOCUMENT_CHARS:
        raise _Unavailable
    if not entry.evidence_sha256:
        return EvidenceDocument(
            entry.file_id,
            entry.sha256,
            text,
            source_url=entry.source_url,
            filename=entry.filename,
            proof_required=entry.proof_required,
        )
    from src.ingest.reviewed_text_evidence import ReviewedTextEvidence
    from src.ingest.table_evidence import TABLE_EVIDENCE_JSON
    from src.repositories import document_reader_access_repo

    if scope is None:
        raise _Unavailable
    payload = document_reader_access_repo().workbook_evidence(scope, entry.file_id, entry.sha256, entry.evidence_sha256)
    if payload is None:
        raise _Unavailable
    encoded = payload.encode("utf-8")
    if len(encoded) != entry.evidence_bytes or hashlib.sha256(encoded).hexdigest() != entry.evidence_sha256:
        raise _Unavailable
    evidence = TABLE_EVIDENCE_JSON.validate_json(payload)
    if isinstance(evidence, ReviewedTextEvidence):
        if evidence.manifest_sha256 != entry.reviewed_manifest_sha256 or evidence.prepared_sha256 != entry.sha256:
            raise _Unavailable
        text = data.decode("utf-8")
        if len(text) > MAX_DOCUMENT_CHARS:
            raise _Unavailable
    return EvidenceDocument(
        entry.file_id,
        entry.sha256,
        text,
        source_url=entry.source_url,
        table_evidence=evidence,
        filename=entry.filename,
        proof_required=entry.proof_required,
    )


def _load(principal: Any, ids: tuple[str, ...], managed_only: bool) -> EvidenceSnapshot:
    from src.sharepoint_access.scope import read_scope_for_request

    entries = _manifest(principal, ids, managed_only)
    evidence_scope = read_scope_for_request(principal) if any(entry.evidence_sha256 for entry in entries) else None
    documents = []
    chars = 0
    for entry in entries:
        doc = _read(entry, evidence_scope)
        chars += len(doc.text)
        if chars > MAX_SNAPSHOT_CHARS:
            raise _Unavailable
        documents.append(doc)
    return EvidenceSnapshot(_token(ids, entries), tuple(documents), True)


def _token(ids: tuple[str, ...], entries: tuple[_Entry, ...]) -> str:
    return hashlib.sha256(json.dumps([ids, [astuple(e) for e in entries]], separators=(",", ":")).encode()).hexdigest()


def run_exhaustive_for_collections(
    principal: Any,
    collection_ids: Sequence[str],
    query: ExhaustiveQuery,
    *,
    managed_only: bool = False,
    verify_evidence: Callable[[EvidenceDocument], bool] | None = None,
    note_file_revisions: Callable[[tuple[tuple[str, str], ...]], None] | None = None,
) -> ExhaustiveResult:
    validate_exhaustive_collections(collection_ids)
    ids = tuple(sorted(set(collection_ids)))

    def current(original: EvidenceSnapshot) -> bool:
        return (
            _load(principal, ids, managed_only).token == original.token
            and _token(ids, _manifest(principal, ids, managed_only)) == original.token
        )

    with bounded_statements(_QUERY_BUDGET_MS):
        try:
            snapshot = _load(principal, ids, managed_only)
        except (_Unavailable, OSError, UnicodeError, ValidationError, sa.exc.SQLAlchemyError):
            return ExhaustiveResult("incomplete", "scope_unavailable")
        if verify_evidence is not None and not all(verify_evidence(document) for document in snapshot.documents):
            return ExhaustiveResult("incomplete", "incompatible_evidence")
        result = execute_exhaustive_query(query, snapshot, current)
        if result.reason != "scope_unavailable" and note_file_revisions is not None:
            note_file_revisions(tuple((doc.file_id, doc.revision) for doc in snapshot.documents))
        return result
