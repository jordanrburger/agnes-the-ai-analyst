from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.ingest.embeddings import BUILTIN_MODELS, builtin_dimension, builtin_model_key, vector_model_key
from src.knowledge_repository import search_mirror
from src.search.index_mirror import mirror_enabled, mirror_safely
from src.knowledge_repository.privacy import scope_text
from src.knowledge_repository.reader import SHARED, RepositoryReader
from src.search.words import words

_FTS_CONFIG = "simple"
_MAX_TERMS = 8
_CANDIDATE_CAP = 2000
_RETIRE_TIMEOUT_MS = 30_000
DAILY_ACTION_ITEMS_PATTERN = r"(^|/)action-items(/|-[0-9]{4}-[0-9]{2}-[0-9]{2}[^/]*$)"


def _terms(query: str) -> list[str]:
    return list(dict.fromkeys(words(query)))[:_MAX_TERMS]


def _like_prefix(prefix: str) -> str:
    return prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _admitted(alias: str) -> str:
    return f"jsonb_exists_any({alias}.label->'federation_scope', CAST(:principals AS text[]))"


def _visible(alias: str, reader: RepositoryReader) -> str:
    if reader.kind == SHARED:
        return f" AND {alias}.visibility = 'normal' AND {_admitted(alias)}"
    return f" AND {alias}.visibility = 'normal'" if reader.normal_notes_only else ""


def _visible_params(reader: RepositoryReader) -> dict[str, Any]:
    return {"principals": list(reader.principals)} if reader.kind == SHARED else {}


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


class KnowledgeRepositoryIndexPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @contextmanager
    def index_lock(self, user_id: str) -> Iterator[bool]:
        key = {"k": f"knowledge-repository-index:{user_id}"}
        with self._engine.connect() as conn:
            held = bool(conn.execute(sa.text("SELECT pg_try_advisory_lock(hashtextextended(:k, 0))"), key).scalar())
            conn.commit()
            try:
                yield held
            finally:
                if held:
                    conn.execute(sa.text("SELECT pg_advisory_unlock(hashtextextended(:k, 0))"), key)
                    conn.commit()

    def indexed_files(self, *, reader: RepositoryReader) -> dict[str, str]:
        user_id = reader.require_indexer()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT path, blob_sha FROM knowledge_repository_files WHERE user_id = :u"), {"u": user_id}
            ).all()
        return {row.path: row.blob_sha for row in rows}

    def replace_file(
        self,
        user_id: str,
        *,
        file: dict[str, Any],
        chunks: list[dict[str, Any]],
        links: list[tuple[str, str]],
    ) -> None:
        path = file["path"]
        dim = builtin_dimension()
        for chunk in chunks:
            embedding = chunk.get("embedding")
            if embedding is not None and len(embedding) != dim:
                raise ValueError(f"embedding must be {dim}-dim, got {len(embedding)}")
        with self._engine.begin() as conn:
            self._delete_paths(conn, user_id, [path])
            conn.execute(
                sa.text(
                    "INSERT INTO knowledge_repository_files (user_id, path, blob_sha, commit_sha, kind, type, title, "
                    "visibility, federation_scope, label, frontmatter, size_bytes, updated_at) VALUES "
                    "(:u, :path, :blob, :commit, :kind, :type, :title, :visibility, :federation_scope, "
                    "CAST(:label AS jsonb), CAST(:frontmatter AS jsonb), :size, :now)"
                ),
                {
                    "u": user_id,
                    "path": path,
                    "blob": file["blob_sha"],
                    "commit": file["commit_sha"],
                    "kind": file.get("kind"),
                    "type": file.get("type"),
                    "title": file.get("title"),
                    "visibility": file["visibility"],
                    "federation_scope": file.get("federation_scope") or "none",
                    "label": json.dumps(file.get("label") or {}),
                    "frontmatter": json.dumps(file.get("frontmatter") or {}, default=str),
                    "size": int(file.get("size_bytes") or 0),
                    "now": datetime.now(UTC),
                },
            )
            for chunk in chunks:
                conn.execute(
                    sa.text(
                        "INSERT INTO knowledge_repository_chunks "
                        "(user_id, path, ordinal, section_path, text, tsv, embedding) VALUES "
                        f"(:u, :path, :ordinal, :section, :text, to_tsvector('{_FTS_CONFIG}', :tsv_text), :embedding)"
                    ),
                    {
                        "u": user_id,
                        "path": path,
                        "ordinal": chunk["ordinal"],
                        "section": chunk.get("section_path"),
                        "text": chunk["text"],
                        "tsv_text": chunk["text"],
                        "embedding": chunk.get("embedding"),
                    },
                )
            for target, text in dict.fromkeys(links):
                conn.execute(
                    sa.text(
                        "INSERT INTO knowledge_repository_links (user_id, from_path, to_path, link_text) "
                        "VALUES (:u, :f, :t, :x) ON CONFLICT DO NOTHING"
                    ),
                    {"u": user_id, "f": path, "t": target, "x": text},
                )
            mirror_safely(conn, "the notes", lambda: search_mirror.sync_paths(conn, user_id, [path]))

    def sync_search_index(self, user_id: str) -> bool:
        if not mirror_enabled():
            return False
        return search_mirror.sync_owner(self._engine, user_id)

    def owners_out_of_sync_with_search_index(self, *, reader: RepositoryReader, limit: int) -> list[str]:
        reader.require_relabel_sweep()
        if not mirror_enabled():
            return []
        return search_mirror.owners_out_of_sync(self._engine, limit)

    def move_file(self, user_id: str, old_path: str, new_path: str, commit_sha: str) -> None:
        with self._engine.begin() as conn:
            self._lock_files(conn, user_id, [old_path, new_path])
            self._delete_paths(conn, user_id, [new_path])
            params = {"u": user_id, "old": old_path, "new": new_path}
            conn.execute(
                sa.text(
                    "UPDATE knowledge_repository_files SET path = :new, commit_sha = :c, updated_at = :now, "
                    "label = jsonb_set(label, '{path}', to_jsonb(CAST(:new_label AS text))) "
                    "WHERE user_id = :u AND path = :old"
                ),
                {**params, "new_label": new_path, "c": commit_sha, "now": datetime.now(UTC)},
            )
            conn.execute(
                sa.text("UPDATE knowledge_repository_chunks SET path = :new WHERE user_id = :u AND path = :old"),
                params,
            )
            conn.execute(
                sa.text(
                    "UPDATE knowledge_repository_links SET from_path = :new WHERE user_id = :u AND from_path = :old"
                ),
                params,
            )
            mirror_safely(conn, "the notes", lambda: search_mirror.sync_paths(conn, user_id, [old_path]), removal=True)
            mirror_safely(conn, "the notes", lambda: search_mirror.sync_paths(conn, user_id, [new_path]))

    def delete_files(self, user_id: str, paths: list[str]) -> None:
        if not paths:
            return
        with self._engine.begin() as conn:
            self._delete_paths(conn, user_id, paths)

    def clear(self, user_id: str, *, conn: Any = None) -> None:
        if conn is None:
            with self._engine.begin() as owned:
                self.clear(user_id, conn=owned)
            return
        self._lock_files(conn, user_id)
        for table in ("knowledge_repository_chunks", "knowledge_repository_links", "knowledge_repository_files"):
            conn.execute(sa.text(f"DELETE FROM {table} WHERE user_id = :u"), {"u": user_id})
        mirror_safely(conn, "the notes", lambda: search_mirror.delete_owner(conn, user_id), removal=True)

    @staticmethod
    def _lock_files(conn: Any, user_id: str, paths: list[str] | None = None) -> None:
        conn.execute(
            sa.text(
                "SELECT 1 FROM knowledge_repository_files WHERE user_id = :u "
                "AND (CAST(:p AS text[]) IS NULL OR path = ANY(:p)) ORDER BY path FOR UPDATE"
            ),
            {"u": user_id, "p": None if paths is None else list(paths)},
        )

    @classmethod
    def _delete_paths(cls, conn: Any, user_id: str, paths: list[str]) -> None:
        cls._lock_files(conn, user_id, paths)
        params = {"u": user_id, "p": list(paths)}
        conn.execute(sa.text("DELETE FROM knowledge_repository_chunks WHERE user_id = :u AND path = ANY(:p)"), params)
        conn.execute(
            sa.text("DELETE FROM knowledge_repository_links WHERE user_id = :u AND from_path = ANY(:p)"), params
        )
        conn.execute(sa.text("DELETE FROM knowledge_repository_files WHERE user_id = :u AND path = ANY(:p)"), params)
        mirror_safely(conn, "the notes", lambda: search_mirror.sync_paths(conn, user_id, list(paths)), removal=True)

    def search_candidates(
        self,
        *,
        reader: RepositoryReader,
        query: str,
        path_prefix: str | None = None,
        note_type: str | None = None,
    ) -> list[dict[str, Any]]:
        from app.switches import switch_value

        user_id = reader.require_index_read()
        terms = _terms(query)
        if not terms:
            return []
        tsquery = " || ".join(f"plainto_tsquery('{_FTS_CONFIG}', :t{i})" for i in range(len(terms)))
        params: dict[str, Any] = {
            "u": user_id,
            "cap": _CANDIDATE_CAP,
            **_visible_params(reader),
            **{f"t{i}": t for i, t in enumerate(terms)},
        }
        filters = _visible("f", reader)
        if path_prefix:
            filters += " AND c.path LIKE :prefix ESCAPE '\\'"
            params["prefix"] = _like_prefix(path_prefix)
        if note_type:
            filters += " AND f.type = :type"
            params["type"] = note_type
        model = vector_model_key()
        chunks = "knowledge_repository_chunks c"
        embedding = "c.embedding"
        vector_join = ""
        if model is not None:
            embedding = "COALESCE(v.embedding, CASE WHEN cardinality(c.embedding) = :vdim THEN c.embedding END)"
            vector_join = " LEFT JOIN knowledge_repository_chunk_vectors v ON v.chunk_id = c.id AND v.model = :vmodel"
            params.update({"vmodel": model, "vdim": BUILTIN_MODELS[model][1]})
        if switch_value("knowledge_repository_search_index"):
            chunks, index_params = search_mirror.chunk_source(builtin_model_key())
            params.update(index_params)
            filters += f" AND {search_mirror.LABEL_MATCHES}"
            embedding = f"COALESCE(c.indexed_embedding, {embedding})"
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT c.id, c.path, c.path AS file_id, c.ordinal, c.section_path, c.text, "
                        f"{embedding} AS embedding, "
                        "f.title, f.type, "
                        "f.kind, f.visibility, f.commit_sha, f.blob_sha "
                        f"FROM {chunks}{vector_join} JOIN knowledge_repository_files f "
                        "ON f.user_id = c.user_id AND f.path = c.path "
                        f"WHERE c.user_id = :u AND c.tsv @@ ({tsquery}){filters} "
                        f"ORDER BY ts_rank_cd(c.tsv, {tsquery}) DESC, c.id LIMIT :cap"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        return [dict(row) for row in rows]

    def file(self, *, reader: RepositoryReader, path: str) -> dict[str, Any] | None:
        user_id = reader.require_index_read()
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT path, blob_sha, commit_sha, kind, type, title, visibility, federation_scope, label, "
                        "frontmatter, size_bytes, updated_at FROM knowledge_repository_files f "
                        f"WHERE f.user_id = :u AND f.path = :p{_visible('f', reader)}"
                    ),
                    {"u": user_id, "p": path, **_visible_params(reader)},
                )
                .mappings()
                .first()
            )
        if row is None:
            return None
        out = dict(row)
        out["label"] = _json(out["label"])
        out["frontmatter"] = _json(out["frontmatter"])
        return out

    def link_rows(self, *, reader: RepositoryReader, path: str, keys: list[str]) -> dict[str, list[dict[str, Any]]]:
        user_id = reader.require_index_read()
        with self._engine.connect() as conn:
            outgoing = (
                conn.execute(
                    sa.text(
                        "SELECT l.to_path AS target, l.link_text FROM knowledge_repository_links l "
                        "JOIN knowledge_repository_files f ON f.user_id = l.user_id AND f.path = l.from_path "
                        f"WHERE l.user_id = :u AND l.from_path = :p{_visible('f', reader)} "
                        "ORDER BY l.to_path, l.link_text"
                    ),
                    {"u": user_id, "p": path, **_visible_params(reader)},
                )
                .mappings()
                .all()
            )
            incoming = (
                conn.execute(
                    sa.text(
                        "SELECT l.from_path, l.to_path AS target, l.link_text, f.title FROM knowledge_repository_links l "
                        "JOIN knowledge_repository_files f ON f.user_id = l.user_id AND f.path = l.from_path "
                        f"WHERE l.user_id = :u AND l.to_path = ANY(:k) AND l.from_path <> :p{_visible('f', reader)} "
                        "ORDER BY l.from_path, l.link_text"
                    ),
                    {"u": user_id, "k": keys, "p": path, **_visible_params(reader)},
                )
                .mappings()
                .all()
            )
        return {"outgoing": [dict(r) for r in outgoing], "incoming": [dict(r) for r in incoming]}

    def all_paths(self, *, reader: RepositoryReader) -> list[str]:
        user_id = reader.require_index_read()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT f.path FROM knowledge_repository_files f WHERE f.user_id = :u{_visible('f', reader)} "
                    "ORDER BY f.path"
                ),
                {"u": user_id, **_visible_params(reader)},
            ).all()
        return [row.path for row in rows]

    def owner_labels(self, *, reader: RepositoryReader) -> list[dict[str, Any]]:
        user_id = reader.require_owner()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT path, label FROM knowledge_repository_files WHERE user_id = :u ORDER BY path"),
                {"u": user_id},
            ).all()
        return [{"path": row.path, "label": _json(row.label) or {}} for row in rows]

    def shared_owner_ids(self, *, reader: RepositoryReader) -> list[str]:
        me = reader.require_shared_directory()
        if not reader.principals:
            return []
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT DISTINCT f.user_id FROM knowledge_repository_files f "
                    "WHERE f.federation_scope <> 'none' AND f.visibility = 'normal' AND f.user_id <> :me "
                    f"AND {_admitted('f')} ORDER BY f.user_id"
                ),
                {"me": me, "principals": list(reader.principals)},
            ).all()
        return [row.user_id for row in rows]

    def owners_with_stale_labels(self, *, reader: RepositoryReader, classifier_version: int, limit: int) -> list[str]:
        reader.require_relabel_sweep()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT user_id FROM (SELECT DISTINCT user_id FROM knowledge_repository_files "
                    "WHERE label->>'classifier_version' IS DISTINCT FROM :v) AS stale ORDER BY random() LIMIT :limit"
                ),
                {"v": str(classifier_version), "limit": limit},
            ).all()
        return [row.user_id for row in rows]

    def paths_with_other_embeddings(
        self, *, reader: RepositoryReader, dimension: int, model: str | None = None
    ) -> list[str]:
        user_id = reader.require_indexer()
        covered = ""
        params: dict[str, Any] = {"u": user_id, "dim": dimension}
        if model is not None:
            covered = (
                " AND NOT EXISTS (SELECT 1 FROM knowledge_repository_chunk_vectors v "
                "WHERE v.chunk_id = c.id AND v.model = :model)"
            )
            params["model"] = model
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT DISTINCT path FROM knowledge_repository_chunks c WHERE user_id = :u "
                    f"AND embedding IS NOT NULL AND cardinality(embedding) <> :dim{covered} ORDER BY path"
                ),
                params,
            ).all()
        return [row.path for row in rows]

    @staticmethod
    def _missing_clause(model: str) -> str:
        return (
            "(c.embedding IS NULL OR cardinality(c.embedding) <> :dim) AND c.text <> '' "
            "AND NOT EXISTS (SELECT 1 FROM knowledge_repository_chunk_vectors v "
            "WHERE v.chunk_id = c.id AND v.model = :model)"
        )

    def has_missing_embeddings(self, *, reader: RepositoryReader, model: str) -> bool:
        reader.require_vector_state()
        with self._engine.connect() as conn:
            return bool(
                conn.execute(
                    sa.text(
                        f"SELECT EXISTS (SELECT 1 FROM knowledge_repository_chunks c WHERE {self._missing_clause(model)})"
                    ),
                    {"dim": BUILTIN_MODELS[model][1], "model": model},
                ).scalar()
            )

    def stored_models(self, *, reader: RepositoryReader) -> set[str]:
        reader.require_vector_state()
        found: set[str] = set()
        with self._engine.connect() as conn:
            for key, (_, dim) in BUILTIN_MODELS.items():
                if conn.execute(
                    sa.text(
                        "SELECT EXISTS (SELECT 1 FROM knowledge_repository_chunks WHERE cardinality(embedding) = :dim) "
                        "OR EXISTS (SELECT 1 FROM knowledge_repository_chunk_vectors WHERE model = :model)"
                    ),
                    {"dim": dim, "model": key},
                ).scalar():
                    found.add(key)
        return found

    def drop_retired_vectors(self, *, reader: RepositoryReader, keep_model: str, limit: int) -> int:
        reader.require_vector_state()
        dim = BUILTIN_MODELS[keep_model][1]
        retired = (
            "o.model <> :model AND (EXISTS (SELECT 1 FROM knowledge_repository_chunk_vectors k "
            "WHERE k.chunk_id = o.chunk_id AND k.model = :model) OR EXISTS (SELECT 1 FROM "
            "knowledge_repository_chunks c WHERE c.id = o.chunk_id AND cardinality(c.embedding) = :dim))"
        )
        superseded = (
            "c.embedding IS NOT NULL AND cardinality(c.embedding) <> :dim AND EXISTS (SELECT 1 FROM "
            "knowledge_repository_chunk_vectors v WHERE v.chunk_id = c.id AND v.model = :model)"
        )
        removed = 0
        while removed < limit:
            room = limit - removed
            with self._engine.begin() as conn:
                conn.execute(sa.text(f"SET LOCAL statement_timeout = {_RETIRE_TIMEOUT_MS}"))
                params = {"model": keep_model, "dim": dim, "room": room}
                candidates = list(
                    conn.execute(
                        sa.text(
                            "(SELECT o.chunk_id FROM knowledge_repository_chunk_vectors o "
                            f"WHERE {retired} ORDER BY o.chunk_id LIMIT :room) "
                            "UNION (SELECT c.id FROM knowledge_repository_chunks c "
                            f"WHERE {superseded} ORDER BY c.id LIMIT :room)"
                        ),
                        params,
                    ).scalars()
                )
                conn.execute(
                    sa.text(
                        "SELECT 1 FROM knowledge_repository_files f WHERE EXISTS (SELECT 1 FROM "
                        "knowledge_repository_chunks c WHERE c.id = ANY(:ids) AND c.user_id = f.user_id "
                        "AND c.path = f.path) ORDER BY f.user_id, f.path FOR UPDATE"
                    ),
                    {"ids": candidates},
                )
                handled = list(
                    conn.execute(
                        sa.text(
                            "DELETE FROM knowledge_repository_chunk_vectors WHERE ctid IN (SELECT o.ctid FROM "
                            f"knowledge_repository_chunk_vectors o WHERE o.chunk_id = ANY(:ids) AND {retired} "
                            "LIMIT :room) RETURNING chunk_id"
                        ),
                        {**params, "ids": candidates},
                    ).scalars()
                )
                if len(handled) < room:
                    handled += conn.execute(
                        sa.text(
                            "UPDATE knowledge_repository_chunks SET embedding = NULL WHERE ctid IN "
                            f"(SELECT c.ctid FROM knowledge_repository_chunks c WHERE c.id = ANY(:ids) AND {superseded} "
                            "LIMIT :room) RETURNING id"
                        ),
                        {**params, "ids": candidates, "room": room - len(handled)},
                    ).scalars()
                mirror_safely(
                    conn, "the notes", lambda ids=sorted(set(handled)): search_mirror.sync_chunk_vectors(conn, ids)
                )
            removed += len(handled)
            if set(handled) == set(candidates):
                break
        return removed

    def owners_missing_embeddings(self, *, reader: RepositoryReader, model: str, limit: int) -> list[str]:
        reader.require_relabel_sweep()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT user_id FROM (SELECT DISTINCT c.user_id FROM knowledge_repository_chunks c "
                    f"WHERE {self._missing_clause(model)}) AS missing ORDER BY random() LIMIT :limit"
                ),
                {"dim": BUILTIN_MODELS[model][1], "model": model, "limit": limit},
            ).all()
        return [row.user_id for row in rows]

    def list_missing_embeddings(self, *, reader: RepositoryReader, model: str, limit: int) -> list[dict[str, Any]]:
        user_id = reader.require_indexer()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT c.id, c.text FROM knowledge_repository_chunks c "
                    f"WHERE c.user_id = :u AND {self._missing_clause(model)} ORDER BY c.id LIMIT :limit"
                ),
                {"u": user_id, "dim": BUILTIN_MODELS[model][1], "model": model, "limit": limit},
            ).all()
        return [{"id": row.id, "text": row.text} for row in rows]

    def set_missing_embeddings(self, vectors: dict[int, list[float]], *, reader: RepositoryReader, model: str) -> int:
        user_id = reader.require_indexer()
        dim = BUILTIN_MODELS[model][1]
        for embedding in vectors.values():
            if len(embedding) != dim:
                raise ValueError(f"embedding must be {dim}-dim, got {len(embedding)}")
        stored = 0
        with self._engine.begin() as conn:
            for chunk_id, embedding in vectors.items():
                result = conn.execute(
                    sa.text(
                        "INSERT INTO knowledge_repository_chunk_vectors (chunk_id, model, embedding) "
                        "SELECT id, :model, :embedding FROM knowledge_repository_chunks "
                        "WHERE id = :id AND user_id = :u ON CONFLICT (chunk_id, model) DO NOTHING"
                    ),
                    {"id": chunk_id, "u": user_id, "model": model, "embedding": list(embedding)},
                )
                stored += result.rowcount or 0
            mirror_safely(conn, "the notes", lambda: search_mirror.sync_chunk_vectors(conn, list(vectors)))
        return stored

    def has_stale_labels(self, *, reader: RepositoryReader, classifier_version: int) -> bool:
        user_id = reader.require_indexer()
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT 1 FROM knowledge_repository_files WHERE user_id = :u "
                    "AND label->>'classifier_version' IS DISTINCT FROM :v LIMIT 1"
                ),
                {"u": user_id, "v": str(classifier_version)},
            ).first()
        return row is not None

    def capture_files(self, *, reader: RepositoryReader) -> list[dict[str, Any]]:
        user_id = reader.require_capture()
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT path, blob_sha, commit_sha, kind, type, title, visibility, captured_blob_sha "
                        "FROM knowledge_repository_files WHERE user_id = :u "
                        "AND path !~ :daily ORDER BY path"
                    ),
                    {"u": user_id, "daily": DAILY_ACTION_ITEMS_PATTERN},
                )
                .mappings()
                .all()
            )
        return [dict(row) for row in rows]

    def page_label(self, *, reader: RepositoryReader, path: str, conn: Any = None) -> tuple[str, str | None] | None:
        user_id = reader.require_privacy()
        query = sa.text(
            "SELECT visibility, label->>'federation_scope' FROM knowledge_repository_files "
            "WHERE user_id = :u AND path = :p FOR SHARE"
        )
        if conn is None:
            with self._engine.connect() as owned:
                row = owned.execute(query, {"u": user_id, "p": path}).first()
        else:
            row = conn.execute(query, {"u": user_id, "p": path}).first()
        return (str(row[0]), row[1]) if row is not None else None

    def mark_captured(self, user_id: str, path: str, blob_sha: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE knowledge_repository_files SET captured_blob_sha = :b "
                    "WHERE user_id = :u AND path = :p AND blob_sha = :b"
                ),
                {"u": user_id, "p": path, "b": blob_sha},
            )

    def relabel(self, user_id: str, labels: dict[str, dict[str, Any]], commit_sha: str) -> None:
        if not labels:
            return
        with self._engine.begin() as conn:
            self._lock_files(conn, user_id, list(labels))
            for path, label in labels.items():
                conn.execute(
                    sa.text(
                        "UPDATE knowledge_repository_files SET visibility = :v, federation_scope = :fs, "
                        "label = CAST(:label AS jsonb), commit_sha = :c WHERE user_id = :u AND path = :p"
                    ),
                    {
                        "u": user_id,
                        "p": path,
                        "v": label["visibility"],
                        "fs": scope_text(label["federation_scope"]),
                        "label": json.dumps(label),
                        "c": commit_sha,
                    },
                )
            mirror_safely(conn, "the notes", lambda: search_mirror.sync_paths(conn, user_id, list(labels)))
