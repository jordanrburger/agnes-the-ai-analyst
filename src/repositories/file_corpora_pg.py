"""Postgres-backed repository for ``file_corpora`` (v82).

Mirrors ``src/repositories/file_corpora.py`` (the DuckDB impl) on the
``FileCorporaRepository`` public surface. Cross-engine parity is covered
by ``tests/db_pg/test_file_corpora_contract.py``.
"""

from __future__ import annotations

import builtins
import secrets
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.collection_kinds import FOLDER_ORIGIN
from src.source_anchors import not_anchor_sql

_NOT_ANCHOR = not_anchor_sql("id")


class FileCorporaPgRepository:
    """Postgres twin of ``FileCorporaRepository``."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------

    def create(
        self,
        *,
        name: str,
        slug: str,
        description: str | None,
        created_by: str,
        origin: str = "uploaded",
    ) -> str:
        """Insert a new corpus; returns the generated ``col_*`` id.

        ``origin`` records provenance — ``'uploaded'`` (default) or
        ``'generated'`` (an agent authored it).

        Raises ``IntegrityError`` on slug collision.
        """
        corpus_id = "col_" + secrets.token_hex(8)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO file_corpora "
                    "(id, slug, name, description, created_by, origin) "
                    "VALUES (:id, :slug, :name, :description, :created_by, :origin)"
                ),
                {
                    "id": corpus_id,
                    "slug": slug,
                    "name": name,
                    "description": description,
                    "created_by": created_by,
                    "origin": origin,
                },
            )
        return corpus_id

    def get(self, corpus_id: str, *, include_deleted: bool = False) -> dict[str, Any] | None:
        """Fetch one corpus by id. Returns ``None`` if not found."""
        guard = "" if include_deleted else " AND deleted_at IS NULL"
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT * FROM file_corpora WHERE id = :id AND {_NOT_ANCHOR}{guard}"),
                    {"id": corpus_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def get_by_slug(self, slug: str, *, include_deleted: bool = False) -> dict[str, Any] | None:
        """Fetch one corpus by slug. Returns ``None`` if not found or soft-deleted."""
        guard = "" if include_deleted else " AND deleted_at IS NULL"
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(f"SELECT id FROM file_corpora WHERE slug = :slug AND {_NOT_ANCHOR}{guard}"),
                {"slug": slug},
            ).first()
        return self.get(row[0], include_deleted=include_deleted) if row else None

    def slugs_for_ids(self, corpus_ids: list[str]) -> dict[str, str]:
        """Mirrors the DuckDB sibling — see its docstring for why this
        exists (one query over the caller's already-scoped id list)."""
        if not corpus_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(f"SELECT id, slug FROM file_corpora WHERE id = ANY(:ids) AND {_NOT_ANCHOR} AND deleted_at IS NULL"),
                {"ids": list(corpus_ids)},
            ).all()
        return {r[0]: r[1] for r in rows}

    def names_for_ids(self, corpus_ids: list[str]) -> dict[str, str]:
        if not corpus_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(f"""
                    SELECT id, COALESCE(NULLIF(name, ''), slug, '')
                    FROM file_corpora
                    WHERE id = ANY(:ids) AND {_NOT_ANCHOR} AND deleted_at IS NULL
                    """),
                {"ids": corpus_ids},
            ).all()
        return {corpus_id: name for corpus_id, name in rows}

    def list(
        self,
        *,
        search: str | None = None,
        created_by: str | None = None,
        limit: int = 200,
    ) -> builtins.list[dict[str, Any]]:
        """List live (non-soft-deleted) corpora, name-ordered.

        ``created_by`` filters to one creator in SQL — see the DuckDB
        sibling for why the agent-scope intersection needs the predicate
        rather than a full read.
        """
        query = f"SELECT * FROM file_corpora WHERE {_NOT_ANCHOR} AND deleted_at IS NULL"
        params: dict[str, Any] = {}
        if search:
            query += " AND name ILIKE :search"
            params["search"] = f"%{search}%"
        if created_by:
            query += " AND created_by = :created_by"
            params["created_by"] = created_by
        query += " ORDER BY name LIMIT :limit"
        params["limit"] = limit
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(query), params).mappings().all()
        return [dict(r) for r in rows]

    def list_all(self) -> builtins.list[dict[str, Any]]:
        """Every live corpus, name-ordered — no cap.

        The unbounded twin of :meth:`list`, whose ``limit`` defaults to 200.
        See the DuckDB sibling for why an access decision must not read a
        capped list.
        """
        with self._engine.connect() as conn:
            rows = (
                conn.execute(sa.text(f"SELECT * FROM file_corpora WHERE {_NOT_ANCHOR} AND deleted_at IS NULL ORDER BY name"))
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def soft_delete(self, corpus_id: str) -> None:
        """Set ``deleted_at`` to now (also bumps ``updated_at``). Idempotent."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE file_corpora SET deleted_at = CURRENT_TIMESTAMP, "
                    "updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                ),
                {"id": corpus_id},
            )

    def keep_folder_if_not_single(self, corpus_id: str) -> bool:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "UPDATE file_corpora SET origin = :origin, updated_at = CURRENT_TIMESTAMP "
                    "WHERE id = :id AND deleted_at IS NULL AND coalesce(origin, 'uploaded') = 'uploaded' AND 1 <> "
                    "(SELECT count(*) FROM (SELECT id FROM corpus_files WHERE corpus_id = :id LIMIT 2) AS sample) RETURNING id"
                ),
                {"id": corpus_id, "origin": FOLDER_ORIGIN},
            ).first()
            return row is not None

    def retire_if_empty(self, corpus_id: str) -> bool:
        with self._engine.begin() as conn:
            live = conn.execute(
                sa.text(
                    "SELECT id FROM file_corpora WHERE id = :id AND deleted_at IS NULL AND origin IS DISTINCT FROM :folder FOR UPDATE"
                ),
                {"id": corpus_id, "folder": FOLDER_ORIGIN},
            ).first()
            if live is None:
                return False
            has_files = conn.execute(
                sa.text("SELECT 1 FROM corpus_files WHERE corpus_id = :id LIMIT 1"),
                {"id": corpus_id},
            ).first()
            if has_files is not None:
                return False
            conn.execute(
                sa.text(
                    "UPDATE file_corpora SET deleted_at = CURRENT_TIMESTAMP, "
                    "updated_at = CURRENT_TIMESTAMP WHERE id = :id"
                ),
                {"id": corpus_id},
            )
        return True

    def restore(self, corpus_id: str) -> None:
        """Clear ``deleted_at`` (soft_delete's inverse). Idempotent — see the
        DuckDB sibling for why only automatic soft-deletes may be undone."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE file_corpora SET deleted_at = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = :id"),
                {"id": corpus_id},
            )

    #: Mirrors ``FileCorporaRepository._UPDATABLE`` — the only columns
    #: :meth:`update` may write, and the allowlist that decides which
    #: identifiers reach SQL.
    _UPDATABLE = ("name", "slug", "description")

    def update(self, corpus_id: str, **fields: Any) -> bool:
        """Patch one live corpus's editable metadata. ``True`` if a row matched.

        Presence-based semantics, an unknown column raising ``ValueError``, and
        a slug collision raising (here: ``IntegrityError``) — see the DuckDB
        sibling for the reasoning behind all three.
        """
        unknown = sorted(set(fields) - set(self._UPDATABLE))
        if unknown:
            raise ValueError(f"file_corpora.update: not an updatable column: {unknown}")
        if not fields:
            return False
        cols = list(fields)
        sets = ", ".join(f"{c} = :{c}" for c in cols)  # identifiers come from _UPDATABLE
        params: dict[str, Any] = {c: fields[c] for c in cols}
        params["id"] = corpus_id
        with self._engine.begin() as conn:
            res = conn.execute(
                sa.text(
                    f"UPDATE file_corpora SET {sets}, updated_at = CURRENT_TIMESTAMP "
                    "WHERE id = :id AND deleted_at IS NULL"
                ),
                params,
            )
            return (res.rowcount or 0) > 0
