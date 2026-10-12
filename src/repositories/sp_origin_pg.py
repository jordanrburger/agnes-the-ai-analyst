from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.engine import Engine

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


class SpOriginPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def classify_graph_anchored(self, limit: int) -> int:
        return self._classify(_GRAPH_ANCHORED, limit)

    def classify_sharepoint_children(self, limit: int) -> int:
        return self._classify(_SHAREPOINT_CHILDREN, limit)

    def pending_count(self) -> int:
        sql = sa.text(f"SELECT count(*) FROM (({_GRAPH_ANCHORED}) UNION ({_SHAREPOINT_CHILDREN})) AS pending")
        with self._engine.connect() as conn:
            return int(conn.execute(sql).scalar_one())

    def _classify(self, selection: str, limit: int) -> int:
        sql = sa.text(f"UPDATE corpus_files SET sp_origin = 'sharepoint' WHERE id IN ({selection} LIMIT :limit)")
        with self._engine.begin() as conn:
            return int(conn.execute(sql, {"limit": limit}).rowcount)
