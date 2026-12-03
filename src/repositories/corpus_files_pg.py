"""Postgres-backed repository for ``corpus_files`` (v82).

Mirrors ``src/repositories/corpus_files.py`` (the DuckDB impl) on the
``CorpusFilesRepository`` public surface. Cross-engine parity is covered
by ``tests/db_pg/test_corpus_files_contract.py``.

Tracks the processing lifecycle: pending → processing → indexed | needs_review | rejected.

Implementation notes vs DuckDB:
- ``processing_detail`` is stored as VARCHAR text on both sides (not JSONB)
  so that the DuckDB↔PG behaviour is symmetric: writes go through
  ``json.dumps``, reads come back as text and are decoded to dict by
  ``_decode_row`` on both sides. This avoids the need for JSONB casts
  and keeps the parity contract simple.
"""

from __future__ import annotations

import json
import secrets
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.repositories.corpus_files import _in_flight_counts
from src.source_anchors import not_anchor_sql

if TYPE_CHECKING:
    from src.search.scope import RetrievalScope


class CorpusFilesPgRepository:
    """Postgres twin of ``CorpusFilesRepository``."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @staticmethod
    def _decode_row(row_dict: dict[str, Any]) -> dict[str, Any]:
        """Decode ``processing_detail`` from JSON text to dict (or keep None).

        PG stores the column as VARCHAR (not JSONB), so psycopg returns
        a plain str — we json.loads it here just like the DuckDB side.
        """
        v = row_dict.get("processing_detail")
        if v is None or v == "":
            row_dict["processing_detail"] = None
        elif isinstance(v, str):
            try:
                row_dict["processing_detail"] = json.loads(v)
            except (ValueError, TypeError):
                row_dict["processing_detail"] = None
        # If psycopg already deserialised it (e.g. a future JSONB migration),
        # leave it as-is.
        return row_dict

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------

    def add(
        self,
        *,
        corpus_id: str,
        filename: str,
        sha256: str,
        file_type: str | None,
        size_bytes: int | None,
        storage_path: str | None,
        parent_file_id: str | None = None,
        path: str | None = None,
        sp_origin: str | None = None,
    ) -> str:
        """Insert a new file row with default status 'pending'.

        ``parent_file_id`` links a bundle-extracted child to its archive row.
        ``path`` is an optional caller-supplied logical identity used for
        upsert-on-upload (see ``get_by_path``); NULL keeps plain-insert
        behavior. Returns the generated ``cf_*`` id.
        """
        file_id = "cf_" + secrets.token_hex(8)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO corpus_files "
                    "(id, corpus_id, filename, sha256, file_type, size_bytes, storage_path, parent_file_id, path, sp_origin) "
                    "VALUES (:id, :corpus_id, :filename, :sha256, "
                    "        :file_type, :size_bytes, :storage_path, :parent_file_id, :path, :sp_origin)"
                ),
                {
                    "id": file_id,
                    "corpus_id": corpus_id,
                    "filename": filename,
                    "sha256": sha256,
                    "file_type": file_type,
                    "size_bytes": size_bytes,
                    "storage_path": storage_path,
                    "parent_file_id": parent_file_id,
                    "path": path,
                    "sp_origin": sp_origin or "non_sharepoint",
                },
            )
        return file_id

    def get(self, file_id: str) -> dict[str, Any] | None:
        """Fetch one file row by id. Returns ``None`` if not found."""
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM corpus_files WHERE id = :id"),
                    {"id": file_id},
                )
                .mappings()
                .first()
            )
        return self._decode_row(dict(row)) if row else None

    def get_many(self, file_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not file_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT * FROM corpus_files WHERE id = ANY(:ids)"),
                {"ids": file_ids},
            ).mappings()
            return {row["id"]: self._decode_row(dict(row)) for row in rows}

    def get_by_path(self, corpus_id: str, path: str) -> dict[str, Any] | None:
        """Fetch one file row by its ``(corpus_id, path)`` logical identity.

        Used for upsert-on-upload. Returns ``None`` when no row carries that
        path. ``path=None`` never matches (plain-insert files stay distinct).
        """
        if path is None:
            return None
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM corpus_files "
                        "WHERE corpus_id = :corpus_id AND path = :path "
                        "ORDER BY created_at LIMIT 1"
                    ),
                    {"corpus_id": corpus_id, "path": path},
                )
                .mappings()
                .first()
            )
        return self._decode_row(dict(row)) if row else None

    # Mirrors the DuckDB sibling's ``_ORDER_SQL`` — see its docstring for why
    # ``order`` is mapped through a literal dict and every fragment ends in
    # ``, id ASC``.
    _ORDER_SQL = {
        "oldest": "created_at ASC, id ASC",
        "newest": "created_at DESC, id ASC",
        "updated": "updated_at DESC, id ASC",
        "name": "LOWER(filename) ASC, id ASC",
        "size": "size_bytes DESC NULLS LAST, id ASC",
    }

    @staticmethod
    def _escape_like(value: str) -> str:
        """Escape LIKE metacharacters so untrusted search text matches
        literally (see ``users_pg.py::get_by_email_prefix`` for the same idiom)."""
        return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

    @staticmethod
    def _source(scope: RetrievalScope | None) -> tuple[str, dict[str, Any]]:
        if scope is None:
            return "corpus_files", {}
        readable = scope.readable_files("cf")
        return readable.text, dict(readable.params)

    _PATH_SQL = "LTRIM(COALESCE(path, ''), '/')"

    def _filter_clause(
        self, corpus_id: str, q: str | None, status: str | None, folder: str | None = None
    ) -> tuple[str, dict[str, Any]]:
        """Shared WHERE-clause builder for ``list_for_corpus``/``count_for_corpus``.

        Blank (``None``/empty/whitespace-only) ``q``/``status`` means "no
        filter" — never "match nothing".
        """
        where = ["corpus_id = :corpus_id"]
        params: dict[str, Any] = {"corpus_id": corpus_id}
        if folder is not None:
            folder_norm = folder.strip("/")
            if folder_norm:
                where.append(
                    f"{self._PATH_SQL} LIKE :folder_in ESCAPE '\\' "
                    f"AND {self._PATH_SQL} NOT LIKE :folder_deeper ESCAPE '\\'"
                )
                prefix = self._escape_like(folder_norm) + "/"
                params["folder_in"] = f"{prefix}%"
                params["folder_deeper"] = f"{prefix}%/%"
            else:
                where.append(f"strpos({self._PATH_SQL}, '/') = 0")
        q_norm = q.strip() if q else ""
        if q_norm:
            pattern = f"%{self._escape_like(q_norm)}%"
            where.append("(LOWER(filename) LIKE LOWER(:q) ESCAPE '\\' OR LOWER(path) LIKE LOWER(:q) ESCAPE '\\')")
            params["q"] = pattern
        status_norm = status.strip() if status else ""
        if status_norm:
            where.append("processing_status = :status")
            params["status"] = status_norm
        return " AND ".join(where), params

    def list_ids_outside_sharepoint(self, corpus_id: str) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT id FROM corpus_files WHERE corpus_id = :corpus_id AND sp_origin <> 'sharepoint'"),
                {"corpus_id": corpus_id},
            ).all()
        return [r[0] for r in rows]

    def has_files_outside_sharepoint(self, corpus_id: str) -> bool:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT 1 FROM corpus_files WHERE corpus_id = :corpus_id AND sp_origin <> 'sharepoint' LIMIT 1"
                ),
                {"corpus_id": corpus_id},
            ).first()
        return row is not None

    def list_for_corpus(
        self,
        corpus_id: str,
        *,
        limit: int | None = None,
        offset: int = 0,
        q: str | None = None,
        status: str | None = None,
        order: str = "oldest",
        scope: RetrievalScope | None = None,
        folder: str | None = None,
    ) -> list[dict[str, Any]]:
        """Files for a given corpus, paginated/filtered/ordered.

        Backwards compatible: a bare ``list_for_corpus(corpus_id)`` call
        keeps returning every row ordered by ``created_at`` ascending, as it
        always has — 14 existing callers depend on this. A caller acting for
        a reader passes ``scope``; only system jobs omit it.
        """
        source_sql, source_params = self._source(scope)
        where_sql, params = self._filter_clause(corpus_id, q, status, folder)
        params.update(source_params)
        order_sql = self._ORDER_SQL.get(order, self._ORDER_SQL["oldest"])
        sql = f"SELECT * FROM {source_sql} WHERE {where_sql} ORDER BY {order_sql}"
        if limit is not None:
            sql += " LIMIT :limit"
            params["limit"] = limit
        if offset:
            sql += " OFFSET :offset"
            params["offset"] = offset
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), params).mappings().all()
        return [self._decode_row(dict(r)) for r in rows]

    def count_for_corpus(
        self,
        corpus_id: str,
        *,
        q: str | None = None,
        status: str | None = None,
        scope: RetrievalScope | None = None,
        folder: str | None = None,
    ) -> int:
        """Row count for ``list_for_corpus`` under the same ``q``/``status``
        filters (and nothing else — no limit/offset applies to a count)."""
        source_sql, source_params = self._source(scope)
        where_sql, params = self._filter_clause(corpus_id, q, status, folder)
        params.update(source_params)
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text(f"SELECT COUNT(*) AS n FROM {source_sql} WHERE {where_sql}"), params)
                .mappings()
                .first()
            )
        return int(row["n"]) if row else 0

    def subfolders(
        self, corpus_id: str, folder: str = "", *, limit: int = 500, scope: RetrievalScope | None = None
    ) -> list[dict[str, Any]]:
        source_sql, source_params = self._source(scope)
        folder_norm = folder.strip("/")
        prefix = f"{folder_norm}/" if folder_norm else ""
        rest = f"substr({self._PATH_SQL}, {len(prefix) + 1})"
        params: dict[str, Any] = {
            "corpus_id": corpus_id,
            "prefix": f"{self._escape_like(prefix)}%",
            "limit": limit,
            **source_params,
        }
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT split_part({rest}, '/', 1) AS name, COUNT(*) AS files, MAX(created_at) AS updated_at "
                    f"FROM {source_sql} WHERE corpus_id = :corpus_id AND {self._PATH_SQL} LIKE :prefix ESCAPE '\\' "
                    f"AND strpos({rest}, '/') > 1 GROUP BY 1 ORDER BY LOWER(split_part({rest}, '/', 1)), 1 LIMIT :limit"
                ),
                params,
            ).all()
        return [
            {"name": name, "path": f"{prefix}{name}", "files": int(n), "updated_at": updated}
            for name, n, updated in rows
        ]

    def count_under_folder(self, corpus_id: str, folder: str, *, cap: int, scope: RetrievalScope) -> int:
        source_sql, source_params = self._source(scope if scope.sp_active or scope.managed_documents else None)
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text(
                        f"SELECT COUNT(*) FROM (SELECT 1 FROM {source_sql} "
                        "WHERE corpus_id = :corpus_id AND LOWER(path) LIKE LOWER(:prefix) ESCAPE '\\' "
                        "LIMIT :cap) AS under_folder"
                    ),
                    {
                        **source_params,
                        "corpus_id": corpus_id,
                        "prefix": f"{self._escape_like(folder)}/%",
                        "cap": cap,
                    },
                ).scalar_one()
            )

    def count_by_storage_path(self, corpus_id: str, storage_path: str) -> int:
        """How many rows in this corpus reference ``storage_path``.

        Content-addressed blobs are shared (not refcounted): callers use this
        before unlinking a blob so they never wipe one another row still
        points at. ``None``/empty path counts as 0.
        """
        if not storage_path:
            return 0
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT COUNT(*) AS n FROM corpus_files WHERE corpus_id = :corpus_id AND storage_path = :sp"
                    ),
                    {"corpus_id": corpus_id, "sp": storage_path},
                )
                .mappings()
                .first()
            )
        return int(row["n"]) if row else 0

    def count_by_corpus(self, scope: RetrievalScope | None = None) -> dict[str, int]:
        """``corpus_id -> file count`` for every corpus that has readable
        files, in one query. See the DuckDB sibling for why this exists."""
        source_sql, params = self._source(
            scope if scope is not None and (scope.sp_active or scope.managed_documents) else None
        )
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(f"SELECT corpus_id, COUNT(*) AS n FROM {source_sql} GROUP BY corpus_id"), params
            ).all()
        return {r[0]: int(r[1]) for r in rows}

    def list_for_corpora(
        self, corpus_ids: list[str], *, scope: RetrievalScope | None = None
    ) -> dict[str, list[dict[str, Any]]]:
        ids = [str(c) for c in dict.fromkeys(corpus_ids) if c]
        out: dict[str, list[dict[str, Any]]] = {c: [] for c in ids}
        if not ids:
            return out
        source_sql, params = self._source(scope)
        params["ids"] = ids
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT * FROM {source_sql} WHERE corpus_id = ANY(:ids) "
                        f"ORDER BY corpus_id, {self._ORDER_SQL['oldest']}"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        for r in rows:
            row = self._decode_row(dict(r))
            out[str(row["corpus_id"])].append(row)
        return out

    def search_across_corpora(
        self, q: str, *, limit: int = 50, scope: RetrievalScope | None = None
    ) -> list[dict[str, Any]]:
        """Mirrors the DuckDB sibling — see its docstring."""
        q_norm = (q or "").strip()
        if not q_norm:
            return []
        pattern = f"%{self._escape_like(q_norm)}%"
        source_sql, params = self._source(scope)
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT * FROM {source_sql} "
                        "WHERE (LOWER(filename) LIKE LOWER(:q) ESCAPE '\\' OR LOWER(path) LIKE LOWER(:q) ESCAPE '\\') "
                        f"AND {not_anchor_sql('corpus_id')} "
                        "ORDER BY LOWER(filename) ASC, id ASC LIMIT :limit"
                    ),
                    {**params, "q": pattern, "limit": limit},
                )
                .mappings()
                .all()
            )
        return [self._decode_row(dict(r)) for r in rows]

    def match_filenames(
        self,
        scope: RetrievalScope,
        needles: list[str],
        *,
        extra_file_ids: list[str] | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Mirrors the DuckDB sibling — see its docstring for the RBAC
        rationale and the ``extra_file_ids`` (per-file grant) case. The
        scope bounds collections and the SharePoint rule; a per-file grant
        adds only the files named, still subject to the SharePoint rule."""
        if not needles:
            return []
        params: dict[str, Any] = {}
        where: list[str] = []
        if scope.sp_active or scope.managed_documents:
            readable = scope.readable_files("cf")
            params.update(readable.params)
            source_sql = readable.text
            if extra_file_ids:
                inner = scope.readable_files("rf")
                granted = scope.file_visible("cf")
                params.update(inner.params)
                params.update(granted.params)
                params["extra_file_ids"] = list(extra_file_ids)
                source_sql = "corpus_files cf"
                where.append(
                    f"(cf.id IN (SELECT rf.id FROM {inner.text}) OR (cf.id = ANY(:extra_file_ids) AND {granted.text}))"
                )
        else:
            source_sql = "corpus_files cf"
            where.append(not_anchor_sql("cf.corpus_id"))
            corpus_ids = scope.accessible_collection_ids
            if corpus_ids is not None and not corpus_ids and not extra_file_ids:
                return []
            if corpus_ids is not None:
                scope_clauses = []
                if corpus_ids:
                    scope_clauses.append("cf.corpus_id = ANY(:corpus_ids)")
                    params["corpus_ids"] = sorted(corpus_ids)
                if extra_file_ids:
                    scope_clauses.append("cf.id = ANY(:extra_file_ids)")
                    params["extra_file_ids"] = list(extra_file_ids)
                where.append("(" + " OR ".join(scope_clauses) + ")")
        like_clauses = []
        # Ranked so an EXACT name wins the LIMIT window ahead of a mere
        # substring hit — see the DuckDB sibling for the failure this closes
        # (#2591: twenty alphabetically earlier substring
        # matches could spend the whole window, and a citation with two real
        # matches was then reported as naming nothing).
        exact_clauses = []
        for i, n in enumerate(needles):
            key = f"n{i}"
            like_clauses.append(
                f"(LOWER(filename) LIKE LOWER(:{key}) ESCAPE '\\' OR LOWER(path) LIKE LOWER(:{key}) ESCAPE '\\')"
            )
            params[key] = f"%{self._escape_like(n)}%"
            exact_key, tail_key = f"e{i}", f"t{i}"
            exact_clauses.append(
                f"(LOWER(filename) = LOWER(:{exact_key}) OR LOWER(path) = LOWER(:{exact_key}) "
                f"OR LOWER(path) LIKE LOWER(:{tail_key}) ESCAPE '\\')"
            )
            params[exact_key] = n
            params[tail_key] = f"%/{self._escape_like(n)}"
        where.append("(" + " OR ".join(like_clauses) + ")")
        params["limit"] = limit
        rank = "CASE WHEN " + " OR ".join(exact_clauses) + " THEN 0 ELSE 1 END"
        sql = (
            f"SELECT * FROM {source_sql} WHERE {' AND '.join(where)} "
            f"ORDER BY {rank} ASC, LOWER(filename) ASC, id ASC LIMIT :limit"
        )
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), params).mappings().all()
        return [self._decode_row(dict(r)) for r in rows]

    def filenames_for_ids(self, file_ids: list[str]) -> dict[str, str | None]:
        """Mirrors the DuckDB sibling — see its docstring for why this
        exists (the whole-corpus-listing cost it replaces)."""
        if not file_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT id, filename FROM corpus_files WHERE id = ANY(:ids)"),
                {"ids": list(file_ids)},
            ).all()
        return {r[0]: r[1] for r in rows}

    def status_counts_for_corpora(self, corpus_ids: list[str]) -> dict[str, dict[str, int]]:
        """``{corpus_id: {processing_status: count}}`` for exactly the given
        corpus ids, in ONE query. Mirrors the DuckDB sibling — see its
        docstring for why this exists (the per-scope N+1 it replaces)."""
        if not corpus_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT corpus_id, processing_status, COUNT(*) AS n FROM corpus_files "
                    "WHERE corpus_id = ANY(:ids) GROUP BY corpus_id, processing_status"
                ),
                {"ids": list(corpus_ids)},
            ).all()
        out: dict[str, dict[str, int]] = {}
        for corpus_id, status, n in rows:
            out.setdefault(corpus_id, {})[status or "pending"] = int(n)
        return out

    def in_flight_counts_for_corpora(self, corpus_ids: list[str]) -> dict[str, int]:
        if not corpus_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT corpus_id, processing_status, processing_detail, COUNT(*) AS n FROM corpus_files "
                    "WHERE corpus_id = ANY(:ids) "
                    "AND (processing_status IS NULL OR processing_status IN ('pending', 'processing')) "
                    "GROUP BY corpus_id, processing_status, processing_detail"
                ),
                {"ids": list(corpus_ids)},
            ).all()
        return _in_flight_counts(rows)

    def top_folder_status_counts(self, corpus_id: str) -> dict[str, dict[str, int]]:
        """Mirrors the DuckDB sibling — see its docstring."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT CASE WHEN path IS NOT NULL AND strpos(path, '/') > 0 "
                    "THEN split_part(path, '/', 1) ELSE '' END AS top_folder, "
                    "processing_status, COUNT(*) AS n FROM corpus_files "
                    "WHERE corpus_id = :id GROUP BY top_folder, processing_status"
                ),
                {"id": corpus_id},
            ).all()
        out: dict[str, dict[str, int]] = {}
        for top_folder, status, n in rows:
            out.setdefault(top_folder, {})[status or "pending"] = int(n)
        return out

    def extension_status_counts(self, corpus_ids: list[str]) -> dict[str, dict[str, dict[str, int]]]:
        """Mirrors the DuckDB sibling — see its docstring."""
        if not corpus_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT extension, processing_status, COUNT(*) AS n, "
                    "  COALESCE(SUM(size_bytes), 0) AS bytes FROM ( "
                    "  SELECT processing_status, size_bytes, "
                    "    CASE WHEN strpos(basename, '.') > 0 "
                    "         THEN lower(reverse(split_part(reverse(basename), '.', 1))) "
                    "         ELSE '' END AS extension "
                    "  FROM ( "
                    "    SELECT processing_status, size_bytes, "
                    "      reverse(split_part(reverse(COALESCE(path, '')), '/', 1)) AS basename "
                    "    FROM corpus_files WHERE corpus_id = ANY(:ids) "
                    "  ) basenames "
                    ") extensions "
                    "GROUP BY extension, processing_status"
                ),
                {"ids": list(corpus_ids)},
            ).all()
        out: dict[str, dict[str, dict[str, int]]] = {}
        for extension, status, n, size_bytes in rows:
            out.setdefault(extension, {})[status or "pending"] = {"count": int(n), "bytes": int(size_bytes or 0)}
        return out

    def list_children(self, parent_file_id: str) -> list[dict[str, Any]]:
        """All child rows extracted from the given archive file, by created_at."""
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text("SELECT * FROM corpus_files WHERE parent_file_id = :pid ORDER BY created_at"),
                    {"pid": parent_file_id},
                )
                .mappings()
                .all()
            )
        return [self._decode_row(dict(r)) for r in rows]

    def set_status(
        self,
        file_id: str,
        *,
        status: str,
        detail: dict[str, Any] | None = None,
    ) -> None:
        """Update processing_status (and optionally processing_detail).

        ``detail`` is serialised to JSON text before writing — matches
        the DuckDB side's VARCHAR storage.
        """
        detail_json = json.dumps(detail) if detail is not None else None
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE corpus_files "
                    "SET processing_status = :status, "
                    "    processing_detail = :detail, "
                    "    updated_at = CURRENT_TIMESTAMP "
                    "WHERE id = :id"
                ),
                {"status": status, "detail": detail_json, "id": file_id},
            )

    def move_to_corpus(self, file_id: str, target_corpus_id: str, *, expected_corpus_id: str | None = None) -> bool:
        """Reparent a file into another corpus (the Library's drag-and-drop).

        Returns False if the file doesn't exist. ``path`` is cleared — see the
        DuckDB twin for why, and for what ``expected_corpus_id`` (a
        compare-and-set against concurrent moves) is for.
        """
        sql = "UPDATE corpus_files SET corpus_id = :cid, path = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = :id"
        params: dict[str, Any] = {"cid": target_corpus_id, "id": file_id}
        if expected_corpus_id is not None:
            sql += " AND corpus_id = :expected"
            params["expected"] = expected_corpus_id
        with self._engine.begin() as conn:
            res = conn.execute(sa.text(sql), params)
            return bool(res.rowcount)

    def delete(self, file_id: str) -> None:
        """Hard-delete a file row (individual files are not soft-deleted)."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("DELETE FROM corpus_files WHERE id = :id"),
                {"id": file_id},
            )

    def update_in_place(
        self,
        file_id: str,
        *,
        filename: str,
        sha256: str,
        file_type: str | None,
        size_bytes: int | None,
        storage_path: str | None,
        path: str | None,
        sp_origin: str | None = None,
    ) -> None:
        """Postgres twin of the DuckDB ``update_in_place`` — see its
        docstring (fact-graph-over-Collections §6 prerequisite)."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE corpus_files "
                    "SET filename = :filename, sha256 = :sha256, file_type = :file_type, "
                    "    size_bytes = :size_bytes, storage_path = :storage_path, path = :path, "
                    "    sp_origin = CASE WHEN :sp_origin = 'sharepoint' THEN 'sharepoint' ELSE sp_origin END, "
                    "    updated_at = CURRENT_TIMESTAMP "
                    "WHERE id = :id"
                ),
                {
                    "filename": filename,
                    "sha256": sha256,
                    "file_type": file_type,
                    "size_bytes": size_bytes,
                    "storage_path": storage_path,
                    "path": path,
                    "sp_origin": sp_origin,
                    "id": file_id,
                },
            )

    def update_path(self, file_id: str, *, path: str | None, filename: str) -> None:
        """Postgres twin of the DuckDB ``update_path`` — see its docstring."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE corpus_files SET filename = :filename, path = :path, "
                    "    updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                ),
                {"filename": filename, "path": path, "id": file_id},
            )
