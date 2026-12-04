from __future__ import annotations

import hashlib
import re
import time
from collections.abc import Callable, Collection, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.artifacts import search_mirror
from src.db_pg import exceeded_statement_bound
from src.search.index_mirror import mirror_enabled, mirror_safely


@dataclass(frozen=True)
class SectionRow:
    page_id: str
    ordinal: int
    heading_path: str
    text: str
    embedding: Sequence[float] | None
    page_version: int = 0
    origin: str | None = None
    section_id: str | None = None
    section_sha256: str | None = None
    parser_version: int | None = None


INDEX_FORMAT = 3

_PAGE_STAMP = (
    "CAST(:format AS text) || ':' || md5(coalesce((SELECT string_agg(ap.id || chr(9) || ap.head_version::text "
    "|| chr(9) || coalesce(ap.title, ''), chr(10) ORDER BY ap.id COLLATE \"C\") FROM artifact_pages ap "
    "WHERE ap.artifact_id = p.id AND ap.kind = 'page' AND ap.head_version IS NOT NULL AND ap.trashed_at IS NULL AND :pages), ''))"
)


def index_stamp(pages: Sequence[tuple[str, int, str]]) -> str:
    ordered = sorted(pages, key=lambda page: page[0].encode("utf-8"))
    body = "\n".join(f"{page_id}\t{int(version)}\t{title}" for page_id, version, title in ordered)
    return f"{INDEX_FORMAT}:{hashlib.md5(body.encode('utf-8'), usedforsecurity=False).hexdigest()}"


def stamp_format(stamp: str | None) -> int:
    head = (stamp or "").split(":", 1)[0]
    return int(head) if head.isdigit() else 0


def vector_literal(values: Sequence[float]) -> str:
    return "[" + ",".join(repr(float(v)) for v in values) + "]"


SAMPLE_OVERDRAW = 4


def sample_percent(estimated_rows: float | None, wanted: int) -> float:
    rows = float(estimated_rows or 0)
    if rows <= 0:
        return 100.0
    return max(0.01, min(100.0, 100.0 * SAMPLE_OVERDRAW * max(1, int(wanted)) / rows))


def _bound(conn: sa.Connection, timeout_ms: int) -> None:
    if timeout_ms > 0:
        for name in ("statement_timeout", "lock_timeout"):
            conn.execute(sa.text("SELECT set_config(:name, :ms, true)"), {"name": name, "ms": str(int(timeout_ms))})


def _version_at_least(text: str | None, wanted: tuple[int, ...]) -> bool:
    parts = []
    for part in (text or "").split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts) >= wanted


def array_literal(values: Sequence[float]) -> str:
    return "{" + ",".join(repr(float(v)) for v in values) + "}"


_ARTIFACT_LOCK = "SELECT pg_advisory_xact_lock(hashtext('artifact_search_sections:' || :id))"
_PARENT_LOCK = "SELECT 1 FROM artifacts WHERE id = :id FOR KEY SHARE"
_SCHEMA_LOCK = "SELECT pg_advisory_xact_lock(hashtext('artifact_search_sections:schema'))"
_EMBEDDING_TYPE = (
    "SELECT format_type(a.atttypid, a.atttypmod) FROM pg_attribute a "
    "WHERE a.attrelid = to_regclass('artifact_search_sections') AND a.attname = 'embedding' "
    "AND NOT a.attisdropped"
)


HNSW_MAX_DIMENSIONS = 2000
_INDEX_BUILD_LOCK = "hashtext('artifact_search_sections:hnsw')"
_INLINE_LOCK = "hashtext('artifact_search_sections:inline')"
_EMBEDDING_COLUMN = (
    "SELECT format_type(a.atttypid, a.atttypmod), a.attstorage, col_description(a.attrelid, a.attnum) "
    "FROM pg_attribute a WHERE a.attrelid = to_regclass('artifact_search_sections') "
    "AND a.attname = 'embedding' AND NOT a.attisdropped"
)
_INLINE_DONE = "inline vectors: done"
_INLINE_AFTER = "inline vectors: after "
_INLINE_NOTE = re.compile(r"inline vectors: (done|after [A-Za-z0-9_-]+)")
_SET_INLINE = "ALTER TABLE artifact_search_sections ALTER COLUMN embedding SET STORAGE MAIN"
_INLINE_REWRITE_MAX_ROWS = 100_000
_INLINE_REWRITE_ARTIFACTS = 200
_INLINE_BUDGET_S = 60.0
_INLINE_MIN_BATCH_MS = 30_000
_INLINE_REWRITE_ROWS = 3000
_INLINE_BATCH = (
    "SELECT artifact_id FROM ("
    "SELECT artifact_id, count(*) AS n, sum(count(*)) OVER (ORDER BY artifact_id) AS running "
    "FROM artifact_search_sections WHERE artifact_id > :after AND embedding IS NOT NULL "
    "GROUP BY artifact_id ORDER BY artifact_id LIMIT :n) t "
    "WHERE running - n < :rows ORDER BY artifact_id"
)
_TEMPLATE_LOCK = "hashtext('artifact_search_sections:templates')"


def _is_vector(kind: object) -> bool:
    return bool(kind) and str(kind).startswith("vector")


HNSW_EF_SEARCH_MAX = 1000


def hnsw_ef_search(listed: int) -> int:
    return min(max(100, int(listed)), HNSW_EF_SEARCH_MAX)


def hnsw_index_name(dimensions: int) -> str:
    return f"ix_artifact_search_sections_hnsw_{int(dimensions)}"


def _home_only_index_name(dimensions: int) -> str:
    return f"ix_artifact_search_sections_embedding_hnsw_{int(dimensions)}"


def hnsw_index_state(conn: sa.Connection, dimensions: int) -> bool | None:
    return conn.execute(
        sa.text("SELECT i.indisvalid FROM pg_index i WHERE i.indexrelid = to_regclass(:name)"),
        {"name": hnsw_index_name(dimensions)},
    ).scalar()


class ArtifactSearchSectionsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def vector_enabled(self, timeout_ms: int = 0) -> bool:
        with self._engine.connect() as conn:
            _bound(conn, timeout_ms)
            return _is_vector(conn.execute(sa.text(_EMBEDDING_TYPE)).scalar())

    def vector_pending(self, timeout_ms: int = 0) -> bool:
        with self._engine.connect() as conn:
            _bound(conn, timeout_ms)
            kind = conn.execute(sa.text(_EMBEDDING_TYPE)).scalar()
            if kind is None or _is_vector(kind):
                return False
            return (
                conn.execute(sa.text("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")).first() is not None
            )

    def cache_key(self) -> str:
        return str(self._engine.url)

    def vector_index_ready(self, dimensions: int) -> bool:
        dims = int(dimensions)
        if not 0 < dims <= HNSW_MAX_DIMENSIONS:
            return False
        with self._engine.connect() as conn:
            return hnsw_index_state(conn, dims) is True

    def template_artifact_ids(self, fingerprint: str) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT DISTINCT artifact_id FROM artifact_search_sections "
                    "WHERE model_fingerprint = :fp AND embedding IS NOT NULL ORDER BY artifact_id"
                ),
                {"fp": fingerprint},
            ).all()
        return [r[0] for r in rows]

    def template_signature(self, fingerprint: str) -> tuple[int, int]:
        with self._engine.connect() as conn:
            count, keys = conn.execute(
                sa.text(
                    "SELECT count(*), COALESCE(sum(hashtextextended("
                    "artifact_id || '|' || page_id || '|' || ordinal || '|' || generation, 0)::numeric), 0) "
                    "FROM artifact_search_sections WHERE model_fingerprint = :fp AND embedding IS NOT NULL"
                ),
                {"fp": fingerprint},
            ).one()
        return int(count), int(keys)

    @contextmanager
    def template_lock(self) -> Iterator[bool]:
        with self._engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            held = bool(conn.execute(sa.text(f"SELECT pg_try_advisory_lock({_TEMPLATE_LOCK})")).scalar())
            try:
                yield held
            finally:
                if held:
                    conn.execute(sa.text(f"SELECT pg_advisory_unlock({_TEMPLATE_LOCK})"))

    def template_counts(
        self,
        *,
        fingerprint: str,
        dimensions: int,
        listed: int,
        similarity: float,
        artifact_ids: Sequence[str] | None = None,
        keys: Sequence[tuple[str, str, int, int]] | None = None,
        timeout_ms: int = 0,
    ) -> list[dict]:
        dims = int(dimensions)
        if keys is not None:
            if not keys:
                return []
            chosen = (
                "(s.artifact_id, s.page_id, s.ordinal, s.generation) IN (SELECT * FROM unnest("
                "CAST(:k_ids AS varchar[]), CAST(:k_pages AS varchar[]), CAST(:k_ordinals AS int[]), "
                "CAST(:k_generations AS bigint[])))"
            )
            params: dict = {
                "k_ids": [k[0] for k in keys],
                "k_pages": [k[1] for k in keys],
                "k_ordinals": [int(k[2]) for k in keys],
                "k_generations": [int(k[3]) for k in keys],
            }
        else:
            if not artifact_ids:
                return []
            chosen = "s.artifact_id = ANY(:ids)"
            params = {"ids": list(artifact_ids or [])}
        params.update(fp=fingerprint, listed=int(listed), distance=1.0 - float(similarity))
        with self._engine.begin() as conn:
            _bound(conn, timeout_ms)
            conn.execute(sa.text("SELECT set_config('hnsw.ef_search', :ef, true)"), {"ef": str(hnsw_ef_search(listed))})
            version = conn.execute(sa.text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")).scalar()
            if _version_at_least(version, (0, 8, 0)):
                conn.execute(sa.text("SELECT set_config('hnsw.iterative_scan', 'relaxed_order', true)"))
            rows = (
                conn.execute(
                    sa.text(
                        f"""
                        SELECT s.artifact_id, s.page_id, s.ordinal, s.generation, s.template,
                               c.within, c.artifacts
                          FROM artifact_search_sections s
                          CROSS JOIN LATERAL (
                            SELECT count(*) AS within, count(DISTINCT n.artifact_id) AS artifacts
                              FROM (SELECT o.artifact_id,
                                           o.embedding::vector({dims}) <=> s.embedding::vector({dims}) AS d
                                      FROM artifact_search_sections o
                                     WHERE vector_dims(o.embedding) = {dims} AND o.artifact_id <> s.artifact_id
                                       AND o.model_fingerprint = :fp
                                     ORDER BY o.embedding::vector({dims}) <=> s.embedding::vector({dims})
                                     LIMIT :listed) n
                             WHERE n.d <= :distance
                          ) c
                         WHERE {chosen} AND s.model_fingerprint = :fp
                           AND s.embedding IS NOT NULL AND vector_dims(s.embedding) = {dims}
                        """
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def set_templates(
        self,
        artifact_ids: Sequence[str],
        page_ids: Sequence[str],
        ordinals: Sequence[int],
        generations: Sequence[int],
        flags: Sequence[bool],
        timeout_ms: int = 0,
    ) -> int:
        if not artifact_ids:
            return 0
        grouped: dict[str, list[int]] = {}
        for position, artifact_id in enumerate(artifact_ids):
            grouped.setdefault(artifact_id, []).append(position)
        changed = 0
        for artifact_id in sorted(grouped):
            positions = grouped[artifact_id]
            with self._engine.begin() as conn:
                _bound(conn, timeout_ms)
                if not self._lock(conn, artifact_id):
                    continue
                updated = conn.execute(
                    sa.text(
                        "UPDATE artifact_search_sections t SET template = v.flag "
                        "FROM unnest(CAST(:ids AS varchar[]), CAST(:pages AS varchar[]), CAST(:ordinals AS int[]), "
                        "CAST(:generations AS bigint[]), CAST(:flags AS boolean[])) "
                        "AS v(artifact_id, page_id, ordinal, generation, flag) "
                        "WHERE t.artifact_id = v.artifact_id AND t.page_id = v.page_id AND t.ordinal = v.ordinal "
                        "AND t.generation = v.generation AND t.template <> v.flag"
                    ),
                    {
                        "ids": [artifact_ids[i] for i in positions],
                        "pages": [page_ids[i] for i in positions],
                        "ordinals": [int(ordinals[i]) for i in positions],
                        "generations": [int(generations[i]) for i in positions],
                        "flags": [bool(flags[i]) for i in positions],
                    },
                ).rowcount
                if updated:
                    self._mirror(conn, [artifact_id], with_vectors=False)
            changed += updated
        return changed

    def generations(self, timeout_ms: int = 0) -> dict[str, tuple[int, int]]:
        with self._engine.connect() as conn:
            _bound(conn, timeout_ms)
            rows = conn.execute(
                sa.text(
                    "SELECT artifact_id, max(generation), "
                    "coalesce(sum(hashtext(page_id || ':' || ordinal::text)::bigint) FILTER (WHERE template), 0) "
                    "FROM artifact_search_sections GROUP BY artifact_id"
                )
            ).all()
        return {r[0]: (int(r[1]), int(r[2])) for r in rows}

    def count(
        self, fingerprint: str, dimensions: int, artifact_ids: Sequence[str] | None = None, timeout_ms: int = 0
    ) -> int:
        with self._engine.connect() as conn:
            _bound(conn, timeout_ms)
            return int(
                conn.execute(
                    sa.text(
                        "SELECT count(*) FROM artifact_search_sections WHERE model_fingerprint = :fp "
                        "AND embedding IS NOT NULL AND cardinality(embedding::real[]) = :dims "
                        "AND (CAST(:ids AS varchar[]) IS NULL OR artifact_id = ANY(CAST(:ids AS varchar[])))"
                    ),
                    {
                        "fp": fingerprint,
                        "dims": int(dimensions),
                        "ids": None if artifact_ids is None else list(artifact_ids),
                    },
                ).scalar_one()
            )

    def vectors(
        self, artifact_ids: Sequence[str], fingerprint: str, dimensions: int, batch: int = 2000, timeout_ms: int = 0
    ) -> Iterator[list[tuple]]:
        if not artifact_ids:
            return
        with self._engine.connect() as conn:
            _bound(conn, timeout_ms)
            result = conn.execution_options(stream_results=True).execute(
                sa.text(
                    "SELECT artifact_id, page_id, ordinal, version_number, generation, embedding, template "
                    "FROM artifact_search_sections "
                    "WHERE artifact_id = ANY(:ids) AND model_fingerprint = :fp AND embedding IS NOT NULL "
                    "AND cardinality(embedding::real[]) = :dims"
                ),
                {"ids": list(artifact_ids), "fp": fingerprint, "dims": int(dimensions)},
            )
            for rows in result.partitions(batch):
                yield [tuple(r) for r in rows]

    def sample_texts(
        self, fingerprint: str, limit: int, timeout_ms: int = 0, *, tablesample: bool = True
    ) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            _bound(conn, timeout_ms)
            estimate = conn.execute(
                sa.text("SELECT reltuples FROM pg_class WHERE oid = to_regclass('artifact_search_sections')")
            ).scalar()
            draw = "TABLESAMPLE SYSTEM (CAST(:pct AS real)) " if tablesample else ""
            rows = conn.execute(
                sa.text(
                    "WITH s AS MATERIALIZED ("
                    "SELECT artifact_id, page_id, heading_path, text, version_number, page_version "
                    f"FROM artifact_search_sections {draw}"
                    "WHERE model_fingerprint = :fp AND text <> '') "
                    "SELECT s.artifact_id, s.page_id, s.heading_path, s.text, p.title, ap.title AS page_title "
                    "FROM s "
                    "JOIN artifacts p ON p.id = s.artifact_id "
                    "LEFT JOIN artifact_pages ap ON ap.id = s.page_id AND ap.artifact_id = s.artifact_id "
                    "AND ap.kind = 'page' "
                    "WHERE p.status <> 'trashed' AND s.version_number = p.head_version "
                    "AND (s.page_id = '' OR (ap.id IS NOT NULL AND ap.trashed_at IS NULL "
                    "AND ap.head_version = s.page_version)) "
                    "ORDER BY random() LIMIT :limit"
                ),
                {
                    "fp": fingerprint,
                    "limit": max(0, int(limit)),
                    **({"pct": sample_percent(estimate, limit)} if tablesample else {}),
                },
            ).mappings()
            return [dict(r) for r in rows]

    def enable_vector(self) -> bool:
        with self._engine.begin() as conn:
            conn.execute(sa.text(_SCHEMA_LOCK))
            kind = conn.execute(sa.text(_EMBEDDING_TYPE)).scalar()
            if kind is None:
                return False
            if _is_vector(kind):
                return True
            if not conn.execute(sa.text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")).first():
                try:
                    with conn.begin_nested():
                        conn.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
                except sa.exc.DBAPIError:
                    return False
            conn.execute(sa.text("DELETE FROM artifact_search_sections"))
            mirror_safely(conn, "the artifact sections", lambda: search_mirror.delete_all(conn))
            conn.execute(
                sa.text("ALTER TABLE artifact_search_sections ALTER COLUMN embedding TYPE vector USING NULL::vector")
            )
            conn.execute(sa.text(_SET_INLINE))
            self._note_inline(conn, _INLINE_DONE)
        return True

    @staticmethod
    def _note_inline(conn: sa.Connection, note: str) -> None:
        if not _INLINE_NOTE.fullmatch(note):
            raise ValueError("unexpected characters in an artifact id")
        conn.execute(sa.text(f"COMMENT ON COLUMN artifact_search_sections.embedding IS '{note}'"))

    def ensure_inline_vectors(self, budget_s: float = _INLINE_BUDGET_S) -> bool:
        deadline = time.monotonic() + budget_s
        with self._engine.connect() as conn:
            if not conn.execute(sa.text(f"SELECT pg_try_advisory_lock({_INLINE_LOCK})")).scalar():
                return False
            conn.commit()
            try:
                return self._rewrite_inline(conn, deadline)
            finally:
                conn.rollback()
                conn.execute(sa.text(f"SELECT pg_advisory_unlock({_INLINE_LOCK})"))
                conn.commit()

    def _rewrite_inline(self, conn: sa.Connection, deadline: float) -> bool:
        column = conn.execute(sa.text(_EMBEDDING_COLUMN)).first()
        conn.commit()
        if column is None or not _is_vector(column[0]):
            return True
        _kind, storage, note = column
        if storage == "m" and note == _INLINE_DONE:
            return True
        with conn.begin():
            conn.execute(sa.text("SET LOCAL lock_timeout = '5s'"))
            conn.execute(sa.text(_SET_INLINE))
            if note is None:
                rows = conn.execute(
                    sa.text("SELECT count(*) FROM (SELECT 1 FROM artifact_search_sections LIMIT :cap) s"),
                    {"cap": _INLINE_REWRITE_MAX_ROWS + 1},
                ).scalar()
                if rows > _INLINE_REWRITE_MAX_ROWS:
                    self._note_inline(conn, _INLINE_DONE)
                    return True
        after = note.removeprefix(_INLINE_AFTER) if note and note.startswith(_INLINE_AFTER) else ""
        took = 0.0
        while True:
            remaining = deadline - time.monotonic()
            if took and remaining < took * 1.5:
                return False
            started = time.monotonic()
            try:
                with conn.begin():
                    conn.execute(sa.text("SET LOCAL lock_timeout = '5s'"))
                    conn.execute(
                        sa.text(f"SET LOCAL statement_timeout = {max(int(remaining * 1000), _INLINE_MIN_BATCH_MS)}")
                    )
                    ids = (
                        conn.execute(
                            sa.text(_INLINE_BATCH),
                            {"after": after, "n": _INLINE_REWRITE_ARTIFACTS, "rows": _INLINE_REWRITE_ROWS},
                        )
                        .scalars()
                        .all()
                    )
                    if not ids:
                        self._note_inline(conn, _INLINE_DONE)
                        return True
                    conn.execute(
                        sa.text(
                            "UPDATE artifact_search_sections SET embedding = (embedding::real[])::vector "
                            "WHERE artifact_id = ANY(:ids) AND embedding IS NOT NULL"
                        ),
                        {"ids": ids},
                    )
                    after = ids[-1]
                    self._note_inline(conn, _INLINE_AFTER + after)
            except sa.exc.DBAPIError as exc:
                if exceeded_statement_bound(exc):
                    return False
                raise
            took = time.monotonic() - started

    def ensure_vector_index(self, dimensions: int) -> bool:
        dims = int(dimensions)
        if not 0 < dims <= HNSW_MAX_DIMENSIONS or not self.vector_enabled():
            return False
        with self._engine.connect() as conn:
            built = hnsw_index_state(conn, dims) is True
        name = hnsw_index_name(dims)
        if built:
            self._drop_home_only_index(dims)
            return True
        with self._engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            if not conn.execute(sa.text(f"SELECT pg_try_advisory_lock({_INDEX_BUILD_LOCK})")).scalar():
                return False
            try:
                state = hnsw_index_state(conn, dims)
                if state is True:
                    return True
                if state is False:
                    conn.execute(sa.text(f"DROP INDEX CONCURRENTLY IF EXISTS {name}"))
                conn.execute(
                    sa.text(
                        f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON artifact_search_sections "
                        f"USING hnsw ((embedding::vector({dims})) vector_cosine_ops) "
                        f"WHERE vector_dims(embedding) = {dims}"
                    )
                )
                if hnsw_index_state(conn, dims) is not True:
                    return False
                conn.execute(sa.text(f"DROP INDEX CONCURRENTLY IF EXISTS {_home_only_index_name(dims)}"))
                return True
            finally:
                conn.execute(sa.text(f"SELECT pg_advisory_unlock({_INDEX_BUILD_LOCK})"))

    def _drop_home_only_index(self, dims: int) -> None:
        with self._engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            if (
                conn.execute(sa.text("SELECT to_regclass(:name)"), {"name": _home_only_index_name(dims)}).scalar()
                is not None
            ):
                conn.execute(sa.text(f"DROP INDEX CONCURRENTLY IF EXISTS {_home_only_index_name(dims)}"))

    @staticmethod
    def _lock(conn: sa.Connection, artifact_id: str) -> bool:
        if conn.execute(sa.text(_PARENT_LOCK), {"id": artifact_id}).first() is None:
            return False
        conn.execute(sa.text(_ARTIFACT_LOCK), {"id": artifact_id})
        return True

    def next_generation(self) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(sa.text("SELECT (extract(epoch FROM clock_timestamp()) * 1000000)::bigint")).scalar_one()
            )

    @staticmethod
    def _newer_than(conn: sa.Connection, artifact_id: str, generation: int, ignore: str | None = None) -> bool:
        stored = conn.execute(
            sa.text(
                "SELECT max(generation) FROM artifact_search_sections WHERE artifact_id = :id "
                "AND (CAST(:ignore AS text) IS NULL OR model_fingerprint <> CAST(:ignore AS text))"
            ),
            {"id": artifact_id, "ignore": ignore},
        ).scalar()
        return stored is not None and int(stored) > generation

    @staticmethod
    def _newer_format(conn: sa.Connection, artifact_id: str) -> bool:
        stamp = conn.execute(
            sa.text(
                "SELECT index_stamp FROM artifact_search_sections "
                "WHERE artifact_id = :id AND page_id = '' AND ordinal = 0 ORDER BY generation DESC LIMIT 1"
            ),
            {"id": artifact_id},
        ).scalar()
        return stamp_format(stamp) > INDEX_FORMAT

    def vectors_by_text(self, artifact_id: str, fingerprint: str) -> dict[str, list[float]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT text, CAST(embedding AS text) FROM artifact_search_sections "
                    "WHERE artifact_id = :id AND model_fingerprint = :fp AND embedding IS NOT NULL AND text <> ''"
                ),
                {"id": artifact_id, "fp": fingerprint},
            ).all()
        return {text: [float(v) for v in literal[1:-1].split(",")] for text, literal in rows if len(literal) > 2}

    def texts(self, keys: Sequence[tuple[str, str, int]], fingerprint: str) -> set[tuple[str, str, int, str]]:
        if not keys:
            return set()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT artifact_id, page_id, ordinal, text FROM artifact_search_sections "
                    "WHERE model_fingerprint = :fp AND (artifact_id, page_id, ordinal) IN (SELECT * FROM unnest("
                    "CAST(:ids AS varchar[]), CAST(:pages AS varchar[]), CAST(:ordinals AS int[])))"
                ),
                {
                    "fp": fingerprint,
                    "ids": [k[0] for k in keys],
                    "pages": [k[1] for k in keys],
                    "ordinals": [int(k[2]) for k in keys],
                },
            ).all()
        return {(r[0], r[1], int(r[2]), r[3]) for r in rows}

    def replace(
        self,
        artifact_id: str,
        *,
        version_number: int,
        fingerprint: str,
        generation: int,
        sections: Sequence[SectionRow],
        stamp: str,
        current_fingerprint: Callable[[], str | None],
        keep_fingerprint: str | None = None,
        ignore_fingerprint: str | None = None,
    ) -> bool:
        with self._engine.begin() as conn:
            if not self._lock(conn, artifact_id):
                return False
            if self._newer_than(conn, artifact_id, generation - 1, ignore_fingerprint) or self._newer_format(
                conn, artifact_id
            ):
                return False
            head = conn.execute(
                sa.text(
                    "SELECT p.head_version, hv.state, p.status FROM artifacts p "
                    "LEFT JOIN artifact_versions hv ON hv.artifact_id = p.id AND hv.number = p.head_version "
                    "WHERE p.id = :id FOR KEY SHARE OF p"
                ),
                {"id": artifact_id},
            ).first()
            if head is None or head[0] != version_number or head[1] != "live" or head[2] == "trashed":
                return False
            if current_fingerprint() != fingerprint:
                return False
            conn.execute(
                sa.text(
                    "DELETE FROM artifact_search_sections WHERE artifact_id = :id "
                    "AND (CAST(:keep AS text) IS NULL OR model_fingerprint <> CAST(:keep AS text))"
                ),
                {"id": artifact_id, "keep": keep_fingerprint},
            )
            as_vector = _is_vector(conn.execute(sa.text(_EMBEDDING_TYPE)).scalar())
            render = vector_literal if as_vector else array_literal
            rows = [
                {
                    "id": artifact_id,
                    "page": s.page_id,
                    "page_version": int(s.page_version),
                    "ordinal": s.ordinal,
                    "version": version_number,
                    "heading": s.heading_path,
                    "text": s.text,
                    "embedding": render(s.embedding) if s.embedding is not None else None,
                    "fp": fingerprint,
                    "stamp": stamp,
                    "gen": generation,
                    "origin": s.origin,
                    "section_id": s.section_id,
                    "section_sha256": s.section_sha256,
                    "parser_version": s.parser_version,
                }
                for s in sections
            ]
            if rows:
                cast = "vector" if as_vector else "real[]"
                conn.execute(
                    sa.text(
                        "INSERT INTO artifact_search_sections (artifact_id, page_id, page_version, ordinal, "
                        "version_number, heading_path, text, embedding, model_fingerprint, index_stamp, generation, "
                        "origin, section_id, section_sha256, parser_version, indexed_at) "
                        "VALUES (:id, :page, :page_version, :ordinal, :version, :heading, :text, "
                        f"CAST(:embedding AS {cast}), :fp, :stamp, :gen, :origin, :section_id, :section_sha256, "
                        ":parser_version, now())"
                    ),
                    rows,
                )
            self._mirror(conn, [artifact_id])
        return True

    def delete(self, artifact_id: str, *, generation: int) -> bool:
        with self._engine.begin() as conn:
            if not self._lock(conn, artifact_id):
                return True
            if self._newer_than(conn, artifact_id, generation):
                return False
            conn.execute(sa.text("DELETE FROM artifact_search_sections WHERE artifact_id = :id"), {"id": artifact_id})
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_search_sections (artifact_id, page_id, ordinal, version_number, "
                    "heading_path, text, embedding, model_fingerprint, generation, indexed_at) "
                    "VALUES (:id, '', 0, 0, '', '', NULL, '', :gen, now())"
                ),
                {"id": artifact_id, "gen": generation},
            )
            self._mirror(conn, [artifact_id])
        return True

    def mark_stale(self, artifact_id: str, *, generation: int) -> bool:
        with self._engine.begin() as conn:
            if not self._lock(conn, artifact_id):
                return False
            if self._newer_than(conn, artifact_id, generation) or self._newer_format(conn, artifact_id):
                return False
            stored = conn.execute(
                sa.text(
                    "SELECT index_stamp FROM artifact_search_sections "
                    "WHERE artifact_id = :id AND page_id = '' AND ordinal = 0 ORDER BY generation DESC LIMIT 1"
                ),
                {"id": artifact_id},
            ).scalar()
            cleared = f"{stamp_format(stored)}:" if stored else ""
            conn.execute(
                sa.text(
                    "DELETE FROM artifact_search_sections WHERE artifact_id = :id "
                    "AND (origin = 'decisions' OR origin IS NULL)"
                ),
                {"id": artifact_id},
            )
            fenced = conn.execute(
                sa.text(
                    "UPDATE artifact_search_sections SET index_stamp = :stamp, generation = :gen "
                    "WHERE artifact_id = :id AND page_id = '' AND ordinal = 0"
                ),
                {"id": artifact_id, "gen": generation, "stamp": cleared},
            ).rowcount
            if not fenced:
                conn.execute(
                    sa.text(
                        "INSERT INTO artifact_search_sections (artifact_id, page_id, ordinal, version_number, "
                        "heading_path, text, embedding, model_fingerprint, index_stamp, generation, indexed_at) "
                        "VALUES (:id, '', 0, 0, '', '', NULL, '', :stamp, :gen, now())"
                    ),
                    {"id": artifact_id, "gen": generation, "stamp": cleared},
                )
            self._mirror(conn, [artifact_id])
        return True

    def has_missing_embeddings(self, model: str) -> bool:
        from app.artifacts.knowledge import enabled
        from app.switches import switch_value
        from src.artifacts.search_models import builtin_config_for

        config = builtin_config_for(model) if switch_value("better_search") else None
        return config is not None and bool(self.stale_ids(config.fingerprint, 1, pages=bool(enabled())))

    def stored_models(self) -> set[str]:
        from src.artifacts.search_models import builtin_key_of_fingerprint

        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT DISTINCT model_fingerprint FROM artifact_search_sections WHERE embedding IS NOT NULL")
            ).all()
        return {key for key in (builtin_key_of_fingerprint(r[0]) for r in rows) if key}

    def drop_other_fingerprints(self, keep_fingerprint: str, limit: int) -> int:
        with self._engine.connect() as conn:
            candidates = list(
                conn.execute(
                    sa.text(
                        "SELECT DISTINCT artifact_id FROM (SELECT artifact_id FROM artifact_search_sections "
                        "WHERE model_fingerprint NOT IN ('', :fp) LIMIT :limit) c ORDER BY artifact_id"
                    ),
                    {"fp": keep_fingerprint, "limit": int(limit)},
                ).scalars()
            )
        dropped = 0
        for artifact_id in candidates:
            if dropped >= limit:
                break
            with self._engine.begin() as conn:
                if not self._lock(conn, artifact_id):
                    continue
                removed = conn.execute(
                    sa.text(
                        "DELETE FROM artifact_search_sections WHERE ctid IN ("
                        "SELECT ctid FROM artifact_search_sections "
                        "WHERE artifact_id = :id AND model_fingerprint NOT IN ('', :fp) LIMIT :left)"
                    ),
                    {"id": artifact_id, "fp": keep_fingerprint, "left": int(limit) - dropped},
                ).rowcount
                if removed:
                    self._mirror(conn, [artifact_id])
            dropped += removed
        return dropped

    def _mirror(self, conn: sa.Connection, artifact_ids: Sequence[str], *, with_vectors: bool = True) -> None:
        mirror_safely(
            conn, "the artifact sections", lambda: self._sync_locked(conn, artifact_ids, with_vectors=with_vectors)
        )

    @staticmethod
    def _sync_locked(conn: sa.Connection, artifact_ids: Sequence[str], *, with_vectors: bool = True) -> None:
        for artifact_id in artifact_ids:
            conn.execute(sa.text(_ARTIFACT_LOCK), {"id": artifact_id})
        search_mirror.sync_artifacts(conn, artifact_ids, with_vectors=with_vectors)

    def sync_search_index(self, artifact_ids: Sequence[str]) -> int:
        if not mirror_enabled():
            return 0
        for artifact_id in artifact_ids:
            with self._engine.begin() as conn:
                self._sync_locked(conn, [artifact_id])
        return len(artifact_ids)

    def artifacts_out_of_sync_with_search_index(self, limit: int, after: str | None = None) -> list[str]:
        if not mirror_enabled():
            return []
        return search_mirror.artifacts_out_of_sync(self._engine, limit, after)

    def search_index_drift_window(self) -> str | None:
        if not mirror_enabled():
            return None
        return search_mirror.drift_window(self._engine)

    def stale_ids(
        self, fingerprint: str, limit: int, exclude: Collection[str] = (), *, pages: bool = False
    ) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT p.id FROM artifacts p "
                    "JOIN artifact_versions hv ON hv.artifact_id = p.id AND hv.number = p.head_version "
                    "WHERE hv.state = 'live' AND p.import_state IS NULL AND p.id <> ALL(:exclude) "
                    "AND ((p.status <> 'trashed' AND NOT EXISTS (SELECT 1 FROM artifact_search_sections s "
                    "WHERE s.artifact_id = p.id AND s.page_id = '' AND s.ordinal = 0 "
                    "AND s.version_number = p.head_version AND s.model_fingerprint = :fp "
                    f"AND s.index_stamp = {_PAGE_STAMP})) "
                    "OR (p.status = 'trashed' AND EXISTS (SELECT 1 FROM artifact_search_sections s "
                    "WHERE s.artifact_id = p.id AND s.version_number <> 0))) "
                    "ORDER BY p.updated_at DESC, p.id LIMIT :limit"
                ),
                {
                    "fp": fingerprint,
                    "limit": int(limit),
                    "exclude": list(exclude),
                    "format": str(INDEX_FORMAT),
                    "pages": bool(pages),
                },
            ).all()
        return [r[0] for r in rows]
