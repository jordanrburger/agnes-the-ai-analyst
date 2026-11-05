from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.source_anchors import not_anchor_sql

_NAMED = """
    named AS (
        SELECT DISTINCT c.corpus_file_id AS file_id, c.fact_id AS node_id
        FROM claims c WHERE c.corpus_id = :cid AND c.fact_id IS NOT NULL
        UNION
        SELECT c.corpus_file_id, e.src FROM claims c JOIN edges e ON e.id = c.edge_id WHERE c.corpus_id = :cid
        UNION
        SELECT c.corpus_file_id, e.dst FROM claims c JOIN edges e ON e.id = c.edge_id WHERE c.corpus_id = :cid
    )
"""

_RESOLVABLE = """
    candidates AS (
        SELECT n.file_id, n.node_id, a.type, a.natural_key,
               COUNT(*) OVER (PARTITION BY n.file_id, n.node_id) AS k
        FROM named n
        JOIN node_aliases a ON a.fact_id = n.node_id
        JOIN node_alias_sources s ON s.type = a.type AND s.natural_key = a.natural_key AND s.corpus_id = :cid
    ),
    resolvable AS (
        SELECT DISTINCT c.file_id, c.node_id, c.type, c.natural_key FROM candidates c
        WHERE c.k = 1 AND NOT EXISTS (
            SELECT 1 FROM node_aliases u
            WHERE u.fact_id = c.node_id
              AND NOT EXISTS (
                  SELECT 1 FROM node_alias_sources us WHERE us.type = u.type AND us.natural_key = u.natural_key
              )
        )
    )
"""

_HAS_FILE_ALIAS = """
    EXISTS (
        SELECT 1 FROM node_aliases a
        JOIN node_alias_file_sources fs
          ON fs.type = a.type AND fs.natural_key = a.natural_key AND fs.corpus_file_id = n.file_id
        WHERE a.fact_id = n.node_id
    )
"""

_INSERT = f"""
    WITH {_NAMED}, {_RESOLVABLE}
    INSERT INTO node_alias_file_sources (type, natural_key, corpus_file_id)
    SELECT type, natural_key, file_id FROM resolvable
    ON CONFLICT DO NOTHING
"""

_UNRESOLVED = f"""
    WITH {_NAMED}
    SELECT COUNT(*) FROM named n WHERE NOT {_HAS_FILE_ALIAS}
"""

_DRY_RUN = f"""
    WITH {_NAMED}, {_RESOLVABLE}
    SELECT
        (SELECT COUNT(*) FROM resolvable r WHERE NOT EXISTS (
            SELECT 1 FROM node_alias_file_sources fs
            WHERE fs.type = r.type AND fs.natural_key = r.natural_key AND fs.corpus_file_id = r.file_id
        )) AS written,
        (SELECT COUNT(*) FROM named n
         WHERE NOT EXISTS (SELECT 1 FROM resolvable r WHERE r.file_id = n.file_id AND r.node_id = n.node_id)
           AND NOT {_HAS_FILE_ALIAS}) AS unresolved
"""


class GraphAliasProvenancePgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def _collections(self, conn: Any, corpus_ids: list[str] | None) -> list[str]:
        if corpus_ids is not None:
            return sorted(set(corpus_ids))
        return sorted(conn.execute(sa.text(f"SELECT id FROM file_corpora WHERE {not_anchor_sql('id')}")).scalars().all())

    def _rebuild_one(self, conn: Any, corpus_id: str, dry_run: bool) -> tuple[int, int]:
        params = {"cid": corpus_id}
        if dry_run:
            row = conn.execute(sa.text(_DRY_RUN), params).one()
            return int(row.written), int(row.unresolved)
        written = conn.execute(sa.text(_INSERT), params).rowcount or 0
        return written, int(conn.execute(sa.text(_UNRESOLVED), params).scalar_one())

    def rebuild(self, corpus_ids: list[str] | None = None, *, dry_run: bool = False) -> dict[str, Any]:
        with self._engine.connect() as conn:
            collections = self._collections(conn, corpus_ids)
        written = unresolved = 0
        for corpus_id in collections:
            with self._engine.begin() as conn:
                w, u = self._rebuild_one(conn, corpus_id, dry_run)
            written += w
            unresolved += u
        return {"collections": len(collections), "rows_written": written, "unresolved": unresolved, "dry_run": dry_run}
