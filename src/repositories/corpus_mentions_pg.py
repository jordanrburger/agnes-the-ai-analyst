from __future__ import annotations

from typing import Any

import sqlalchemy as sa

from src.repositories.corpus_chunks_pg import CorpusChunksPgRepository
from src.sharepoint_access.scope import ReadScope, raise_search_work_mem

TIMEOUT_MS = 10_000


class CorpusMentionsPgRepository:
    def __init__(self, engine: sa.engine.Engine):
        self._engine = engine

    def find(
        self,
        scope: ReadScope,
        names: list[str],
        *,
        limit: int,
        hidden: list[str],
        path_prefix: str | None = None,
        formats: list[str] | None = None,
    ) -> tuple[int, int, list[dict[str, Any]]]:
        chunks = scope.readable_chunks("rc")
        files = scope.readable_files("rf")
        cited = scope.readable_chunks("cc")
        any_text = scope.readable_chunks("x")
        chunk_sql, chunk_params = CorpusChunksPgRepository._path_prefix_clause(
            scope, path_prefix, alias="", formats=formats
        )
        file_sql, file_params = CorpusChunksPgRepository._path_prefix_clause(
            scope, path_prefix, alias="", column="rf.id", formats=formats
        )
        match = " || ".join(f"phraseto_tsquery('simple', :m{i})" for i in range(len(names)))
        terms = {f"m{i}": name for i, name in enumerate(names)}
        found = sa.text(
            "WITH hits AS MATERIALIZED ("
            f"  SELECT id, file_id FROM {chunks.text} "
            f"  WHERE to_tsvector('simple', text) @@ ({match}) AND corpus_id <> ALL(CAST(:hidden AS text[])) {chunk_sql}"
            "), per_file AS ("
            "  SELECT file_id, min(id) AS chunk_id, count(*) AS passages FROM hits GROUP BY file_id"
            "), page AS ("
            "  SELECT *, count(*) OVER () AS documents FROM per_file ORDER BY passages DESC, file_id LIMIT :limit"
            ") "
            "SELECT p.documents, p.passages, cc.file_id, cc.corpus_id, cc.id AS chunk_id, cc.ordinal, cc.page, "
            f"  ts_headline('simple', cc.text, {match}, "
            '    \'MaxFragments=1, MaxWords=25, MinWords=8, StartSel="", StopSel=""\') AS snippet '
            f"FROM page p JOIN {cited.text} ON cc.id = p.chunk_id "
            "ORDER BY p.passages DESC, p.file_id"
        )
        unread = sa.text(
            f"SELECT count(*) FROM {files.text} "
            "WHERE rf.corpus_id <> ALL(CAST(:hidden AS text[])) "
            f"  AND NOT EXISTS (SELECT 1 FROM {any_text.text} WHERE x.file_id = rf.id) {file_sql}"
        )
        with self._engine.connect().execution_options(isolation_level="REPEATABLE READ") as conn:
            raise_search_work_mem(conn)
            conn.execute(sa.text(f"SET LOCAL statement_timeout = {TIMEOUT_MS}"))
            rows = (
                conn.execute(
                    found, {**chunks.params, **cited.params, **chunk_params, **terms, "limit": limit, "hidden": hidden}
                )
                .mappings()
                .all()
            )
            not_read = conn.execute(
                unread, {**files.params, **any_text.params, **file_params, "hidden": hidden}
            ).scalar_one()
        documents = int(rows[0]["documents"]) if rows else 0
        return documents, int(not_read), [{k: v for k, v in row.items() if k != "documents"} for row in rows]
