from __future__ import annotations

from typing import Any

import sqlalchemy as sa

from src.repositories.corpus_chunks_pg import CorpusChunksPgRepository
from src.search.words import words
from src.sharepoint_access.scope import ReadScope, raise_search_work_mem

TIMEOUT_MS = 10_000
MAX_WORKERS = 4
_PARALLEL = (
    "parallel_setup_cost = 0",
    "parallel_tuple_cost = 0",
    "min_parallel_table_scan_size = 0",
)


def _any_of(function: str, positions: list[int]) -> str:
    return " || ".join(f"{function}('simple', :m{i})" for i in positions)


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
        match = _any_of("phraseto_tsquery", list(range(len(names))))
        single = [i for i, name in enumerate(names) if len(words(name)) == 1]
        several = [i for i in range(len(names)) if i not in single]
        conditions = []
        if single:
            conditions.append(f"to_tsvector('simple', text) @@ ({_any_of('phraseto_tsquery', single)})")
        if several:
            conditions.append(
                f"to_tsvector('simple', text) @@ ({_any_of('plainto_tsquery', several)}) "
                f"AND coalesce(tsv, to_tsvector('simple', text)) @@ ({_any_of('phraseto_tsquery', several)})"
            )
        hits = " UNION ".join(
            f"SELECT id, file_id FROM {chunks.text} "
            f"WHERE {condition} AND corpus_id <> ALL(CAST(:hidden AS text[])) {chunk_sql}"
            for condition in conditions
        )
        terms = {f"m{i}": name for i, name in enumerate(names)}
        found = sa.text(
            f"WITH hits AS MATERIALIZED ({hits}"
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
            conn.execute(
                sa.text(
                    "SELECT set_config('max_parallel_workers_per_gather', "
                    "least(current_setting('max_parallel_workers_per_gather')::int, :cap)::text, true)"
                ),
                {"cap": MAX_WORKERS},
            )
            for setting in _PARALLEL:
                conn.execute(sa.text(f"SET LOCAL {setting}"))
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
