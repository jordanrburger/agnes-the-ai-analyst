from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Row


class IngestManagedDocumentScope(RuntimeError):
    pass


def has_managed_document_collections(collection_ids: Collection[str]) -> bool:
    from src.repositories import document_reader_access_repo

    if not collection_ids:
        return False
    return not document_reader_access_repo().reserved_collection_ids().isdisjoint(collection_ids)


def require_supported_corpora(documents: Sequence[Mapping[str, Any]]) -> None:
    supplied = {corpus for doc in documents if isinstance(corpus := doc.get("corpus_id"), str)}
    if has_managed_document_collections(supplied):
        raise IngestManagedDocumentScope("This graph producer cannot ingest managed document Collections")


def resolve_ordinary_document(conn: Connection, doc_id: str, corpora: Sequence[str] | None = None) -> Row | None:
    where = "AND cfs.corpus_id = ANY(:corpus_ids)" if corpora is not None else ""
    params: dict[str, Any] = {"doc_id": doc_id}
    if corpora is not None:
        params["corpus_ids"] = list(corpora)
    return conn.execute(
        sa.text(
            f"""SELECT cfs.corpus_id, cfs.corpus_file_id
                FROM corpus_file_sources cfs
                JOIN corpus_files cf ON cf.id = cfs.corpus_file_id
                WHERE cfs.source_doc_id = :doc_id {where}
                  AND NOT EXISTS (
                      SELECT 1 FROM document_source_collections dsc WHERE dsc.collection_id = cfs.corpus_id
                  )
                ORDER BY cfs.corpus_id, (cf.processing_status = 'indexed') DESC, cfs.corpus_file_id
                LIMIT 1"""
        ),
        params,
    ).first()
