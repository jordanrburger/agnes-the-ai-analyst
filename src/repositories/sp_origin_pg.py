from __future__ import annotations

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
    "AND EXISTS (SELECT 1 FROM corpus_files o WHERE o.corpus_id = cf.corpus_id AND ("
    "o.sp_origin = 'sharepoint' OR EXISTS (SELECT 1 FROM corpus_file_sources os "
    "WHERE os.corpus_file_id = o.id AND os.source_stable_id LIKE 'graph:%')))"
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
