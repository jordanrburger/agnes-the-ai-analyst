from __future__ import annotations

import hashlib
import logging
from collections.abc import Iterable
from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal, Protocol

from src.source_links import is_older_revision, safe_source_person, safe_source_url, sync_source_url

if TYPE_CHECKING:
    from src.ingest.table_evidence import TableEvidence

logger = logging.getLogger(__name__)

MAX_ERROR_CHARS = 200
SYNC_DELETE_TRIGGER = "document_source_delete"
MARKDOWN_SUFFIXES = (".md", ".markdown")

Outcome = Literal["added", "updated", "unchanged", "stale"]


@dataclass(frozen=True)
class IncomingDocument:
    stable_id: str
    path: str
    filename: str
    markdown: str
    source_url: str | None = None
    modified_at: datetime | None = None
    modified_by: str | None = None
    image_count: int = 0
    source_sha256: str | None = None
    table_evidence: TableEvidence | None = None

    @property
    def content_hash(self) -> str:
        return self.source_sha256 or hashlib.sha256(self.markdown.encode("utf-8")).hexdigest()

    @property
    def markdown_filename(self) -> str:
        if self.filename.lower().endswith(MARKDOWN_SUFFIXES):
            return self.filename
        return f"{self.filename}.md"


@dataclass(frozen=True)
class SourceChange:
    stable_id: str
    deleted: bool = False
    cursor: str | None = None
    fingerprint: str | None = None


class DocumentSource(Protocol):
    def changes(self, cursor: str | None) -> Iterable[SourceChange]: ...

    def download(self, stable_id: str) -> IncomingDocument: ...


class CollectionUnavailable(RuntimeError):
    pass


class EmptyDocument(ValueError):
    pass


class UnindexableDocument(ValueError):
    pass


class PathTaken(RuntimeError):
    pass


class IngestIncomplete(Exception):
    def __init__(self, filename: str, status: str, detail: Any = None) -> None:
        super().__init__(f"{filename} ended as {status} in the index: {detail}")
        self.filename = filename
        self.status = status
        self.detail = detail


class IngestRejected(IngestIncomplete):
    def __init__(self, filename: str, detail: Any = None) -> None:
        super().__init__(filename, "rejected", detail)


@dataclass(frozen=True)
class IngestOutcome:
    file_id: str
    outcome: Outcome


@dataclass
class SyncResult:
    added: int = 0
    updated: int = 0
    unchanged: int = 0
    deleted: int = 0
    failed: dict[str, str] = field(default_factory=dict)
    cursor: str | None = None
    unindexable: set[str] = field(default_factory=set)


class CollectionSink:
    def __init__(
        self,
        *,
        adopt_unmapped_paths: bool = False,
        managed_connection_id: str | None = None,
        atomic_replacement: bool = False,
        sources: Any = None,
        origin: str | None = None,
        connection_owned: bool = False,
    ) -> None:
        from src.repositories import corpus_file_sources_repo

        self._sources = corpus_file_sources_repo() if sources is None else sources
        self._adopt_unmapped_paths = adopt_unmapped_paths
        self._managed_connection_id = managed_connection_id
        self._atomic_replacement = atomic_replacement
        self._origin = origin
        self._connection_owned = connection_owned

    @staticmethod
    def _require_collection(collection_id: str) -> None:
        from src.repositories import file_corpora_repo

        collection = file_corpora_repo().get(collection_id)
        if collection is None or collection.get("deleted_at") is not None:
            raise CollectionUnavailable(f"collection {collection_id} does not exist or was deleted")

    def ingest(self, collection_id: str, document: IncomingDocument) -> IngestOutcome:
        from app.api.collections import _collection_write_lease, _upsert_corpus_file
        from src.db_pg import bound_transaction
        from src.file_storage import store_corpus_bytes

        if not self._connection_owned:
            self._require_collection(collection_id)
        content_hash = document.content_hash
        with self._sources.document_write_lock(
            collection_id, document.stable_id, fenced=self._connection_owned
        ) as stored_modified_at:
            current_id = self._sources.resolve(collection_id, document.stable_id)
            if current_id is not None and is_older_revision(document.modified_at, stored_modified_at):
                return IngestOutcome(current_id, "stale")
            if not self._connection_owned and (not document.markdown or document.markdown.isspace()):
                raise EmptyDocument(f"{document.stable_id} has no text")
            filename = document.markdown_filename
            if self._connection_owned:
                path, moved_aside = document.path, False
            else:
                path, moved_aside = self._free_path(collection_id, document, current_id)
            stored = store_corpus_bytes(collection_id, filename, document.markdown.encode("utf-8"))
            replacing_atomically = self._atomic_replacement and current_id is not None
            with ExitStack() as stack:
                if replacing_atomically:
                    stack.enter_context(_collection_write_lease(collection_id, self._managed_connection_id))
                    stack.enter_context(bound_transaction())
                file_id, needs_processing, _claims_purged = _upsert_corpus_file(
                    collection_id,
                    path=path,
                    stable_id=document.stable_id,
                    source_doc_id=content_hash[:16],
                    source_sha256_meta=content_hash,
                    filename=filename,
                    sha256=stored.sha256,
                    file_type=stored.ext.lstrip(".") or None,
                    size_bytes=stored.size_bytes,
                    storage_path=stored.storage_path,
                    sources_repo=self._sources,
                    managed_connection_id=self._managed_connection_id,
                    sp_origin=self._origin,
                )
                sync_source_url(
                    self._sources,
                    corpus_file_id=file_id,
                    source_url=safe_source_url(document.source_url),
                    modified_at=document.modified_at,
                    modified_by=safe_source_person(document.modified_by),
                )
                if needs_processing and replacing_atomically:
                    self._index(file_id, filename, document)
        if needs_processing and not replacing_atomically:
            self._index(file_id, filename, document)
        if moved_aside:
            raise PathTaken(f"{document.stable_id}: its path is held by another document, stored under {path}")
        if current_id is None:
            return IngestOutcome(file_id, "added")
        return IngestOutcome(file_id, "updated" if needs_processing else "unchanged")

    def _index(self, file_id: str, filename: str, document: IncomingDocument) -> None:
        from src.ingest.runner import ingest_file
        from src.repositories import corpus_files_repo

        status = ingest_file(file_id, preloaded_text=document.markdown, image_count=document.image_count)
        if status == "rejected" or (not self._connection_owned and status != "indexed"):
            row = corpus_files_repo().get(file_id)
            detail = (row or {}).get("processing_detail")
            raise (
                IngestRejected(filename, detail) if status == "rejected" else IngestIncomplete(filename, status, detail)
            )

    def _free_path(self, collection_id: str, document: IncomingDocument, current_id: str | None) -> tuple[str, bool]:
        from src.repositories import corpus_files_repo

        files = corpus_files_repo()
        holder = files.get_by_path(collection_id, document.path)
        if holder is None or holder["id"] == current_id:
            return document.path, False
        if self._adopt_unmapped_paths and current_id is None and self._sources.get(holder["id"]) is None:
            return document.path, False
        aside = f"{document.path}~{document.stable_id}"
        aside_holder = files.get_by_path(collection_id, aside)
        if aside_holder is not None and aside_holder["id"] != current_id:
            raise PathTaken(
                f"{document.stable_id}: its path and the temporary path {aside} are held by other documents"
            )
        return aside, True

    def delete(self, collection_id: str, stable_id: str) -> bool:
        from app.api.collections import _purge_file_row_with_event, _sweep_facts_orphans_after_delete
        from src.repositories import corpus_files_repo

        from src.ingest.document_source_access import reserved_connection_id

        if reserved_connection_id(collection_id) != self._managed_connection_id:
            raise CollectionUnavailable("The collection is reserved by a different source")
        file_id = self._sources.resolve(collection_id, stable_id)
        if not file_id:
            return False
        row = corpus_files_repo().get(file_id)
        if row is None:
            return False
        _purge_file_row_with_event(collection_id, row, source_stable_id=stable_id)
        _sweep_facts_orphans_after_delete(
            trigger=f"{self._origin}_crawl_delete" if self._origin else SYNC_DELETE_TRIGGER
        )
        return True


def sync_documents(
    source: DocumentSource,
    collection_id: str,
    cursor: str | None = None,
    *,
    sink: CollectionSink | None = None,
    changes: Iterable[SourceChange] | None = None,
) -> SyncResult:
    sink = sink or CollectionSink()
    result = SyncResult(cursor=cursor)
    last_cursor = cursor
    for change in source.changes(cursor) if changes is None else changes:
        stale = False
        try:
            if change.deleted:
                if sink.delete(collection_id, change.stable_id):
                    result.deleted += 1
            else:
                outcome = sink.ingest(collection_id, source.download(change.stable_id)).outcome
                stale = outcome == "stale"
                if outcome == "added":
                    result.added += 1
                elif outcome == "updated":
                    result.updated += 1
                else:
                    result.unchanged += 1
        except Exception as exc:
            if isinstance(exc, UnindexableDocument):
                result.unindexable.add(change.stable_id)
            logger.warning("document source: %s failed (%s)", change.stable_id, type(exc).__name__)
            result.failed[change.stable_id] = f"{type(exc).__name__}: {exc}"[:MAX_ERROR_CHARS]
            continue
        if not stale:
            result.failed.pop(change.stable_id, None)
        if change.cursor is not None:
            last_cursor = change.cursor
    if not result.failed:
        result.cursor = last_cursor
    return result
