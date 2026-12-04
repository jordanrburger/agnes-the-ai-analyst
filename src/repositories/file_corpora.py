"""DuckDB-backed repository for ``file_corpora`` (v82).

A file corpus is a self-service Collection container — an admin or user
creates one, uploads files into it, and the ingestion pipeline turns those
files into ``corpus_files`` rows (and eventually ``corpus_chunks``).

Template: src/repositories/data_packages.py.
"""

from __future__ import annotations

import builtins
import secrets
from typing import Any

import duckdb

from src.collection_kinds import FOLDER_ORIGIN
from src.source_anchors import not_anchor_sql

_NOT_ANCHOR = not_anchor_sql("id")


class FileCorporaRepository:
    """DuckDB twin for the ``file_corpora`` table."""

    def __init__(self, conn: duckdb.DuckDBPyConnection) -> None:
        self.conn = conn

    _COLS = [
        "id",
        "slug",
        "name",
        "description",
        "created_by",
        "origin",
        "created_at",
        "updated_at",
        "deleted_at",
    ]
    _SELECT = ", ".join(_COLS)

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

        ``origin`` records provenance — ``'uploaded'`` (a user brought the
        file in, the default) or ``'generated'`` (an agent authored it).

        Raises ``duckdb.ConstraintException`` if ``slug`` collides.
        """
        corpus_id = "col_" + secrets.token_hex(8)
        self.conn.execute(
            "INSERT INTO file_corpora (id, slug, name, description, created_by, origin) VALUES (?, ?, ?, ?, ?, ?)",
            [corpus_id, slug, name, description, created_by, origin],
        )
        return corpus_id

    def get(self, corpus_id: str, *, include_deleted: bool = False) -> dict[str, Any] | None:
        """Fetch one corpus by id. Returns ``None`` if not found.

        Soft-deleted rows are hidden by default; pass
        ``include_deleted=True`` for the restore path.
        """
        guard = "" if include_deleted else " AND deleted_at IS NULL"
        row = self.conn.execute(
            f"SELECT {self._SELECT} FROM file_corpora WHERE id = ? AND {_NOT_ANCHOR}{guard}",
            [corpus_id],
        ).fetchone()
        if not row:
            return None
        return dict(zip(self._COLS, row))

    def get_by_slug(self, slug: str, *, include_deleted: bool = False) -> dict[str, Any] | None:
        """Fetch one corpus by slug. Returns ``None`` if not found or soft-deleted."""
        guard = "" if include_deleted else " AND deleted_at IS NULL"
        row = self.conn.execute(
            f"SELECT id FROM file_corpora WHERE slug = ? AND {_NOT_ANCHOR}{guard}",
            [slug],
        ).fetchone()
        return self.get(row[0], include_deleted=include_deleted) if row else None

    def slugs_for_ids(self, corpus_ids: list[str]) -> dict[str, str]:
        """``{corpus_id: slug}`` for exactly the given ids, in ONE query.

        The bulk-by-ids counterpart to :meth:`get`, for a caller resolving
        many corpus slugs at once (search's per-hit Library file link,
        §5.9) — the same "one query over the caller's already-scoped id
        list, never a per-hit lookup" shape as
        ``CorpusFilesRepository.filenames_for_ids``. A requested id with no
        matching (live) row is simply absent from the result; deleted
        corpora are excluded so a stale hit never resolves to a slug whose
        page 404s.
        """
        if not corpus_ids:
            return {}
        placeholders = ", ".join("?" for _ in corpus_ids)
        rows = self.conn.execute(
            f"SELECT id, slug FROM file_corpora WHERE id IN ({placeholders}) AND {_NOT_ANCHOR} AND deleted_at IS NULL",
            list(corpus_ids),
        ).fetchall()
        return {r[0]: r[1] for r in rows}

    def names_for_ids(self, corpus_ids: list[str]) -> dict[str, str]:
        if not corpus_ids:
            return {}
        rows = self.conn.execute(
            f"""
            SELECT id, COALESCE(NULLIF(name, ''), slug, '')
            FROM file_corpora
            WHERE id IN (SELECT unnest(?)) AND {_NOT_ANCHOR} AND deleted_at IS NULL
            """,
            [corpus_ids],
        ).fetchall()
        return {corpus_id: name for corpus_id, name in rows}

    def list(
        self,
        *,
        search: str | None = None,
        created_by: str | None = None,
        limit: int = 200,
    ) -> builtins.list[dict[str, Any]]:
        """List live (non-soft-deleted) corpora, name-ordered.

        ``created_by`` filters to one creator in SQL. The agent-scope
        intersection needs exactly that set and runs once per brokered
        request; without the predicate it read the whole table under a
        100k cap and filtered in Python, on the authorization path.
        """
        query = f"SELECT {self._SELECT} FROM file_corpora WHERE {_NOT_ANCHOR} AND deleted_at IS NULL"
        params: list[Any] = []
        if search:
            query += " AND name ILIKE ?"
            params.append(f"%{search}%")
        if created_by:
            query += " AND created_by = ?"
            params.append(created_by)
        query += " ORDER BY name LIMIT ?"
        params.append(limit)
        rows = self.conn.execute(query, params).fetchall()
        return [dict(zip(self._COLS, r)) for r in rows]

    def list_all(self) -> builtins.list[dict[str, Any]]:
        """Every live corpus, name-ordered — no cap.

        The unbounded twin of :meth:`list`, whose ``limit`` defaults to 200.
        Callers that need the whole set rather than a page — an authorization
        input, a full listing, an id→name map — must use this: a silent
        truncation inside an access decision fails *closed*, which surfaces as
        "the grant is broken" rather than "the list was cut off".
        """
        rows = self.conn.execute(
            f"SELECT {self._SELECT} FROM file_corpora WHERE {_NOT_ANCHOR} AND deleted_at IS NULL ORDER BY name"
        ).fetchall()
        return [dict(zip(self._COLS, r)) for r in rows]

    def soft_delete(self, corpus_id: str) -> None:
        """Set ``deleted_at`` to now (also bumps ``updated_at``). Idempotent."""
        self.conn.execute(
            "UPDATE file_corpora SET deleted_at = current_timestamp, updated_at = current_timestamp WHERE id = ?",
            [corpus_id],
        )

    def keep_folder_if_not_single(self, corpus_id: str) -> bool:
        return (
            self.conn.execute(
                "UPDATE file_corpora SET origin = ?, updated_at = current_timestamp "
                "WHERE id = ? AND deleted_at IS NULL AND coalesce(origin, 'uploaded') = 'uploaded' AND 1 <> "
                "(SELECT count(*) FROM (SELECT id FROM corpus_files WHERE corpus_id = ? LIMIT 2) AS sample) RETURNING id",
                [FOLDER_ORIGIN, corpus_id, corpus_id],
            ).fetchone()
            is not None
        )

    def retire_if_empty(self, corpus_id: str) -> bool:
        retired = self.conn.execute(
            "UPDATE file_corpora SET deleted_at = current_timestamp, updated_at = current_timestamp "
            "WHERE id = ? AND deleted_at IS NULL AND origin IS DISTINCT FROM ? "
            "AND NOT EXISTS (SELECT 1 FROM corpus_files WHERE corpus_id = ?) RETURNING id",
            [corpus_id, FOLDER_ORIGIN, corpus_id],
        ).fetchone()
        return retired is not None

    def restore(self, corpus_id: str) -> None:
        """Clear ``deleted_at`` (soft_delete's inverse). Idempotent.

        Only for undoing an AUTOMATIC soft-delete (e.g. the SharePoint
        wizard re-adopting the empty scope collection it tidied away on
        untick) — a user's deliberate delete must never be restored by a
        background flow.
        """
        self.conn.execute(
            "UPDATE file_corpora SET deleted_at = NULL, updated_at = current_timestamp WHERE id = ?",
            [corpus_id],
        )

    #: The only columns :meth:`update` may write. Keys are interpolated into
    #: the SET clause, so this allowlist — never the caller — is what decides
    #: which identifiers reach SQL; an unknown key raises before the statement
    #: is built.
    _UPDATABLE = ("name", "slug", "description")

    def update(self, corpus_id: str, **fields: Any) -> bool:
        """Patch one live corpus's editable metadata. ``True`` if a row matched.

        PRESENCE-based, not value-based: a field that is passed gets written
        even when its value is ``None`` (that is how a description is
        cleared), and a field that is omitted is left untouched. This is what
        lets ``PATCH`` distinguish "clear the description" from "don't touch
        the description" — two requests a single ``description=None`` kwarg
        cannot tell apart.

        Returns ``False`` when no live row matched (missing or soft-deleted),
        so a caller can answer 404 without a second read.

        Raises ``duckdb.ConstraintException`` when ``slug`` collides with
        another corpus — the same failure ``create`` already raises, so the
        API's 409 handling covers both paths unchanged.
        """
        unknown = sorted(set(fields) - set(self._UPDATABLE))
        if unknown:
            raise ValueError(f"file_corpora.update: not an updatable column: {unknown}")
        if not fields:
            return False
        cols = list(fields)
        sets = ", ".join(f"{c} = ?" for c in cols)  # identifiers come from _UPDATABLE
        params: list[Any] = [fields[c] for c in cols] + [corpus_id]
        row = self.conn.execute(
            f"UPDATE file_corpora SET {sets}, updated_at = current_timestamp "
            "WHERE id = ? AND deleted_at IS NULL RETURNING id",
            params,
        ).fetchone()
        return row is not None
