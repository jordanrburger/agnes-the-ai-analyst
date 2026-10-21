from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.collection_sources import scope_index
from src.repositories.source_connections_pg import SourceConnectionsPgRepository

_GRAPH_ANCHORED = (
    "SELECT cf.id FROM corpus_files cf "
    "JOIN corpus_file_sources s ON s.corpus_file_id = cf.id "
    "WHERE cf.sp_origin = 'non_sharepoint' AND s.source_stable_id LIKE 'graph:%'"
)
_SHAREPOINT_CHILDREN = (
    "SELECT c.id FROM corpus_files c "
    "JOIN corpus_files p ON p.id = c.parent_file_id "
    "WHERE c.sp_origin = 'non_sharepoint' AND p.sp_origin = 'sharepoint'"
)
_SCOPE_COLLECTION_FILES = (
    "SELECT cf.id FROM corpus_files cf WHERE cf.sp_origin = 'non_sharepoint' AND cf.corpus_id = ANY(:scope_collections)"
)
_UNANCHORED_IN_SHAREPOINT_COLLECTION = (
    "SELECT cf.id FROM corpus_files cf "
    "WHERE cf.sp_origin = 'non_sharepoint' "
    "AND NOT EXISTS (SELECT 1 FROM corpus_file_sources s WHERE s.corpus_file_id = cf.id) "
    "AND EXISTS (SELECT 1 FROM corpus_file_sources os "
    "WHERE os.corpus_id = cf.corpus_id AND os.source_stable_id LIKE 'graph:%')"
)


class SpOriginPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def classify_graph_anchored(self, limit: int) -> int:
        return self._classify(_GRAPH_ANCHORED, limit)

    def classify_scope_collection_files(self, limit: int) -> int:
        return self._classify(_SCOPE_COLLECTION_FILES, limit, {"scope_collections": self._scope_collection_ids()})

    def classify_unanchored_in_sharepoint_collections(self, limit: int) -> int:
        return self._classify(_UNANCHORED_IN_SHAREPOINT_COLLECTION, limit)

    def classify_sharepoint_children(self, limit: int) -> int:
        return self._classify(_SHAREPOINT_CHILDREN, limit)

    def pending_count(self) -> int:
        sql = sa.text(
            f"SELECT count(*) FROM (({_GRAPH_ANCHORED}) UNION ({_SCOPE_COLLECTION_FILES})"
            f" UNION ({_UNANCHORED_IN_SHAREPOINT_COLLECTION}) UNION ({_SHAREPOINT_CHILDREN})) AS pending"
        )
        with self._engine.connect() as conn:
            return int(conn.execute(sql, {"scope_collections": self._scope_collection_ids()}).scalar_one())

    def _scope_collection_ids(self) -> list[str]:
        connections = SourceConnectionsPgRepository(self._engine).list("sharepoint")
        return sorted(scope_index(connections))

    def _classify(self, selection: str, limit: int, params: dict[str, Any] | None = None) -> int:
        sql = sa.text(f"UPDATE corpus_files SET sp_origin = 'sharepoint' WHERE id IN ({selection} LIMIT :limit)")
        with self._engine.begin() as conn:
            return int(conn.execute(sql, {**(params or {}), "limit": limit}).rowcount)

    def sharepoint_collections(self, collection_ids: Iterable[str]) -> list[dict[str, str]]:
        wanted = sorted(set(collection_ids))
        if not wanted:
            return []
        sql = sa.text(
            "SELECT c.id, COALESCE(c.name, c.slug, c.id) AS name FROM file_corpora c "
            "WHERE c.id = ANY(:collection_ids) AND EXISTS ("
            "SELECT 1 FROM corpus_files cf WHERE cf.corpus_id = c.id AND cf.sp_origin = 'sharepoint') "
            "ORDER BY lower(COALESCE(c.name, c.slug, c.id)), c.id"
        )
        with self._engine.connect() as conn:
            return [{"id": r[0], "name": r[1]} for r in conn.execute(sql, {"collection_ids": wanted})]

    def sharepoint_file_hashes(self, file_ids: Iterable[str]) -> list[tuple[str, str]]:
        wanted = sorted(set(file_ids))
        if not wanted:
            return []
        sql = sa.text(
            "SELECT f.id, f.sha256 FROM corpus_files f "
            "WHERE f.id = ANY(:file_ids) AND f.sp_origin = 'sharepoint' AND f.sha256 IS NOT NULL"
        )
        with self._engine.connect() as conn:
            return [(r[0], r[1]) for r in conn.execute(sql, {"file_ids": wanted})]
