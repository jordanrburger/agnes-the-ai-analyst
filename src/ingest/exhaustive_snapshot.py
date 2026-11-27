from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Generator, Sequence
from contextlib import closing, nullcontext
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

QUERY_BUDGET_MS = 12_000
_SHA = re.compile(r"[0-9a-f]{64}")
PREPARED_TEXT_TYPES = {"md", "markdown", "txt", "text/plain", "text/markdown"}


@dataclass(frozen=True)
class DocumentEntry:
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

    @property
    def indexed_revision(self) -> bool:
        return self.status == "indexed" and _SHA.fullmatch(self.sha256) is not None


class SnapshotUnavailable(Exception):
    pass


def iter_authorized_inventory(
    principal: Any, ids: tuple[str, ...], managed_only: bool, *, limit: int | None = None
) -> Generator[DocumentEntry, None, None]:
    from app.auth.access import can_access_session, can_user_access_collection
    from app.auth.session_principal import PRINCIPAL_TYPES, Principal
    from app.resource_types import ResourceType
    from src.audience_classes import text_withheld_collection_ids
    from src.ingest.document_source_config import reviewed_manifest_approvals
    from src.repositories import document_reader_access_repo
    from src.sharepoint_access.scope import read_scope_for_request

    scope = read_scope_for_request(principal)
    access = document_reader_access_repo()
    managed = set(ids) if managed_only else access.reserved_collection_ids().intersection(ids)
    for collection_id in ids:
        if isinstance(principal, PRINCIPAL_TYPES):
            allowed = can_access_session(cast(Principal, principal), ResourceType.COLLECTION.value, collection_id)
        else:
            allowed = can_user_access_collection(principal, collection_id)
        if not allowed or not scope.can_read_corpus(collection_id):
            raise SnapshotUnavailable
        if collection_id in managed and not scope.managed_snapshot_complete(collection_id):
            raise SnapshotUnavailable
    if text_withheld_collection_ids(principal, ids):
        raise SnapshotUnavailable
    reviewed_digests = reviewed_manifest_approvals() if managed else {}
    stream = (
        closing(access.iter_evidence_manifest(scope, ids))
        if limit is None
        else nullcontext(access.evidence_manifest(scope, ids, limit))
    )
    seen = set()
    with stream as records:
        for r in records:
            seen.add(r[0])
            if r[1] is None:
                continue
            yield DocumentEntry(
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
    if seen != set(ids):
        raise SnapshotUnavailable


def _manifest(principal: Any, ids: tuple[str, ...], managed_only: bool) -> tuple[DocumentEntry, ...]:
    entries = tuple(iter_authorized_inventory(principal, ids, managed_only, limit=MAX_DOCUMENTS + len(ids) + 1))
    if (
        len(entries) > MAX_DOCUMENTS
        or any(not entry.indexed_revision for entry in entries)
        or any(
            entry.file_type.lower() not in PREPARED_TEXT_TYPES or not 0 < entry.size <= MAX_DOCUMENT_CHARS * 4
            for entry in entries
        )
        or sum(entry.size for entry in entries) > MAX_SNAPSHOT_CHARS * 4
        or sum(entry.evidence_bytes for entry in entries) > MAX_SNAPSHOT_CHARS
    ):
        raise SnapshotUnavailable
    return entries


def prepared_bytes(entry: DocumentEntry) -> bytes:
    from src.db import _get_data_dir

    root = (_get_data_dir() / "file_corpora").resolve()
    path = Path(entry.storage_path).resolve(strict=True)
    if not path.is_relative_to(root) or not path.is_file() or path.stem != entry.sha256:
        raise SnapshotUnavailable
    if not 0 <= entry.size <= MAX_DOCUMENT_CHARS * 4 or path.stat().st_size != entry.size:
        raise SnapshotUnavailable
    with path.open("rb") as stream:
        data = stream.read(entry.size + 1)
    if len(data) != entry.size or hashlib.sha256(data).hexdigest() != entry.sha256:
        raise SnapshotUnavailable
    return data


def _read(entry: DocumentEntry, scope: ReadScope | None) -> EvidenceDocument:
    data = prepared_bytes(entry)
    text = data.decode("utf-8-sig")
    if len(text) > MAX_DOCUMENT_CHARS:
        raise SnapshotUnavailable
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
        raise SnapshotUnavailable
    payload = document_reader_access_repo().workbook_evidence(scope, entry.file_id, entry.sha256, entry.evidence_sha256)
    if payload is None:
        raise SnapshotUnavailable
    encoded = payload.encode("utf-8")
    if len(encoded) != entry.evidence_bytes or hashlib.sha256(encoded).hexdigest() != entry.evidence_sha256:
        raise SnapshotUnavailable
    evidence = TABLE_EVIDENCE_JSON.validate_json(payload)
    if isinstance(evidence, ReviewedTextEvidence):
        if evidence.manifest_sha256 != entry.reviewed_manifest_sha256 or evidence.prepared_sha256 != entry.sha256:
            raise SnapshotUnavailable
        text = data.decode("utf-8")
        if len(text) > MAX_DOCUMENT_CHARS:
            raise SnapshotUnavailable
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
            raise SnapshotUnavailable
        documents.append(doc)
    return EvidenceSnapshot(_token(ids, entries), tuple(documents), True)


def _token(ids: tuple[str, ...], entries: tuple[DocumentEntry, ...]) -> str:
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

    with bounded_statements(QUERY_BUDGET_MS):
        try:
            snapshot = _load(principal, ids, managed_only)
        except (SnapshotUnavailable, OSError, UnicodeError, ValidationError, sa.exc.SQLAlchemyError):
            return ExhaustiveResult("incomplete", "scope_unavailable")
        if verify_evidence is not None and not all(verify_evidence(document) for document in snapshot.documents):
            return ExhaustiveResult("incomplete", "incompatible_evidence")
        result = execute_exhaustive_query(query, snapshot, current)
        if result.reason != "scope_unavailable" and note_file_revisions is not None:
            note_file_revisions(tuple((doc.file_id, doc.revision) for doc in snapshot.documents))
        return result
