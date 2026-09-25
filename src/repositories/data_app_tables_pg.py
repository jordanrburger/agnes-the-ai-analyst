"""Postgres repository for ``data_app_tables``.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline").
There is deliberately no ``src/repositories/data_app_tables.py`` DuckDB
sibling: the table landed after the DuckDB app-state backend was frozen, is
registered ``PG``-only in :data:`src.repositories._REGISTRY`, and resolving
it on a DuckDB-backed instance raises
:class:`src.repositories.RequiresPostgresBackend` (translated to a typed
``501`` by ``app/main.py``). See ``docs/migrations.md`` -> "Adding a PG-only
feature (post-A3)".

One row per ``(app_id, table_name)`` — the declared shape of an app-owned
table (hosted data apps' write-back path, see
``migrations/versions/0120_data_app_tables.py`` for the full design
rationale) plus the running stats (``row_count``/``size_bytes``/
``part_count``) a caller can read without re-globbing the table's parquet
directory. The actual rows live as parquet parts under the
``extract.duckdb`` contract (``src/data_apps/tables_store.py``, a later
task); this repository owns only the declaration and the counters, never
the data itself.

``record_append`` is the one write every append request makes, so its three
counter bumps and two timestamp touches happen in a SINGLE atomic ``UPDATE``
— never a read-modify-write from Python, which would lose an increment
under concurrent appends to the same table.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_COLUMNS = (
    "id, app_id, app_slug, table_name, view_name, source_name, columns, primary_key, "
    "description, row_count, size_bytes, part_count, last_append_at, last_compacted_at, "
    "declared_via, created_by, created_at, updated_at"
)


def _decode_row(row: Any) -> dict[str, Any] | None:
    """Turn a mapped DB row into a plain dict with JSONB columns decoded to lists.

    ``psycopg`` already decodes ``JSONB`` to native Python objects for a
    normal SELECT, so this is mostly a `dict(...)` — kept as an explicit
    helper so every read path (nine of them below) agrees on the exact
    shape, rather than each call site reimplementing "did I remember to
    convert the row".
    """
    if row is None:
        return None
    data = dict(row)
    return data


class DataAppTablesPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    # -- create / read ----------------------------------------------------

    def create(
        self,
        *,
        app_id: str,
        app_slug: str,
        table_name: str,
        view_name: str,
        source_name: str,
        columns: list[dict],
        primary_key: list[str] | None,
        description: str,
        declared_via: str,
        created_by: str,
    ) -> dict[str, Any]:
        """Declare a new app-owned table; returns the stored row.

        ``id`` is minted here (``dat_<hex16>``), never accepted from a
        caller — a declaration's identity is the repository's to assign,
        same as every other ``dat_``/``shm_``/``sf_``-prefixed id in this
        codebase.
        """
        table_id = f"dat_{uuid4().hex[:16]}"
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO data_app_tables
                      (id, app_id, app_slug, table_name, view_name, source_name,
                       columns, primary_key, description, declared_via, created_by)
                    VALUES
                      (:id, :app_id, :app_slug, :table_name, :view_name, :source_name,
                       CAST(:columns AS JSONB), CAST(:primary_key AS JSONB), :description,
                       :declared_via, :created_by)
                    """
                ),
                {
                    "id": table_id,
                    "app_id": app_id,
                    "app_slug": app_slug,
                    "table_name": table_name,
                    "view_name": view_name,
                    "source_name": source_name,
                    "columns": json.dumps(columns),
                    "primary_key": json.dumps(primary_key) if primary_key is not None else None,
                    "description": description,
                    "declared_via": declared_via,
                    "created_by": created_by,
                },
            )
        row = self.get(table_id)
        assert row is not None  # just inserted in the same engine
        return row

    def get(self, id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text(f"SELECT {_COLUMNS} FROM data_app_tables WHERE id = :id"), {"id": id})
                .mappings()
                .first()
            )
        return _decode_row(row)

    def get_by_app_table(self, app_id: str, table_name: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM data_app_tables WHERE app_id = :app_id AND table_name = :table_name"
                    ),
                    {"app_id": app_id, "table_name": table_name},
                )
                .mappings()
                .first()
            )
        return _decode_row(row)

    def get_by_view_name(self, view_name: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT {_COLUMNS} FROM data_app_tables WHERE view_name = :view_name"),
                    {"view_name": view_name},
                )
                .mappings()
                .first()
            )
        return _decode_row(row)

    def get_by_slug_table(self, app_slug: str, table_name: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM data_app_tables "
                        "WHERE app_slug = :app_slug AND table_name = :table_name"
                    ),
                    {"app_slug": app_slug, "table_name": table_name},
                )
                .mappings()
                .first()
            )
        return _decode_row(row)

    def list_for_app(self, app_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(f"SELECT {_COLUMNS} FROM data_app_tables WHERE app_id = :app_id ORDER BY table_name ASC"),
                    {"app_id": app_id},
                )
                .mappings()
                .all()
            )
        return [_decode_row(r) for r in rows]  # type: ignore[misc]

    def list_all(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(sa.text(f"SELECT {_COLUMNS} FROM data_app_tables ORDER BY app_id ASC, table_name ASC"))
                .mappings()
                .all()
            )
        return [_decode_row(r) for r in rows]  # type: ignore[misc]

    # -- mutation -----------------------------------------------------------

    def update_columns(
        self,
        id: str,
        columns: list[dict],
        *,
        primary_key: list[str] | None = None,
        description: str | None = None,
    ) -> None:
        """Rewrite the declared column set (additive schema evolution).

        ``primary_key``/``description`` are only overwritten when the
        caller passes a value — ``None`` keeps the existing one, so an
        evolve call that only widens ``columns`` never has to first re-read
        the current description just to pass it back unchanged.
        """
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    UPDATE data_app_tables
                    SET columns = CAST(:columns AS JSONB),
                        primary_key = CASE WHEN :has_pk THEN CAST(:primary_key AS JSONB) ELSE primary_key END,
                        description = COALESCE(:description, description),
                        updated_at = now()
                    WHERE id = :id
                    """
                ),
                {
                    "id": id,
                    "columns": json.dumps(columns),
                    "has_pk": primary_key is not None,
                    "primary_key": json.dumps(primary_key) if primary_key is not None else None,
                    "description": description,
                },
            )

    def record_append(self, id: str, n_rows: int, size_bytes: int) -> bool:
        """Atomically fold one append request's counters into the row.

        A single ``UPDATE ... SET x = x + :n`` — never a Python-side
        read-modify-write — so two concurrent appends to the same table
        both land instead of one clobbering the other's increment.
        """
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    """
                    UPDATE data_app_tables
                    SET row_count = row_count + :n_rows,
                        size_bytes = size_bytes + :size_bytes,
                        part_count = part_count + 1,
                        last_append_at = now(),
                        updated_at = now()
                    WHERE id = :id
                    """
                ),
                {"id": id, "n_rows": n_rows, "size_bytes": size_bytes},
            )
            # ``False`` = no such row any more (the table was deleted between
            # the caller's declaration read and this write) — the caller must
            # treat the append as refused, never as recorded.
            return result.rowcount > 0

    def set_stats(
        self,
        id: str,
        *,
        row_count: int,
        size_bytes: int,
        part_count: int,
        last_compacted_at: datetime | None = None,
    ) -> None:
        """Overwrite the counters wholesale — compaction's authoritative recount.

        Unlike :meth:`record_append`'s incremental bump, this REPLACES the
        stats after compaction has recounted the whole parquet glob, which
        is also how any drift from a best-effort ``_meta`` refresh gets
        corrected.
        """
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    UPDATE data_app_tables
                    SET row_count = :row_count,
                        size_bytes = :size_bytes,
                        part_count = :part_count,
                        last_compacted_at = COALESCE(:last_compacted_at, last_compacted_at),
                        updated_at = now()
                    WHERE id = :id
                    """
                ),
                {
                    "id": id,
                    "row_count": row_count,
                    "size_bytes": size_bytes,
                    "part_count": part_count,
                    "last_compacted_at": last_compacted_at,
                },
            )

    def delete(self, id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(sa.text("DELETE FROM data_app_tables WHERE id = :id"), {"id": id})
        return bool(result.rowcount)

    # -- aggregates -----------------------------------------------------------

    def count_for_app(self, app_id: str) -> int:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text("SELECT COUNT(*) FROM data_app_tables WHERE app_id = :app_id"), {"app_id": app_id}
            ).scalar()
        return int(value or 0)

    def sum_bytes_for_app(self, app_id: str) -> int:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text("SELECT COALESCE(SUM(size_bytes), 0) FROM data_app_tables WHERE app_id = :app_id"),
                {"app_id": app_id},
            ).scalar()
        return int(value or 0)
