from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Row


class IngestManagedDocumentScope(RuntimeError):
    pass


def has_managed_document_collections(collection_ids: set[str]) -> bool:
    from src.repositories import document_reader_access_repo

    if not collection_ids:
        return False
    return not collection_ids.isdisjoint(document_reader_access_repo().reserved_collection_ids())


def require_supported_corpora(documents: Sequence[Mapping[str, Any]]) -> None:
    supplied = {corpus for doc in documents if isinstance(corpus := doc.get("corpus_id"), str)}
    if has_managed_document_collections(supplied):
        raise IngestManagedDocumentScope("This graph producer cannot ingest managed document Collections")


def ordinary_graph_collection_files(files_repo: Any, collection_id: str) -> list[dict[str, Any]]:
    from src.repositories import use_pg
    from src.sharepoint_access.scope import ReadScope

    if not use_pg():
        return files_repo.list_for_corpus(collection_id)
    scope = ReadScope(
        principal=None, reader=None, sp_enforced=False, bypass=False, known_readable=None, managed_documents=True
    )
    return files_repo.list_for_corpus(collection_id, scope=scope)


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
