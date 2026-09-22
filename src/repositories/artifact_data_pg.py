"""Artifact live-data snapshots — POSTGRES-ONLY repository (A3 ratchet).

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
no DuckDB sibling; registered ``PG``-only in
:data:`src.repositories._REGISTRY`; resolving it on a DuckDB-backed instance
raises :class:`src.repositories.RequiresPostgresBackend` (a typed ``501`` at
the API). Schema: migration ``0123_artifacts_live_data``, model
``src.models.publications.ArtifactDataSnapshot``. Spec:
``docs/superpowers/specs/2026-09-22-artifacts-wave2-design.md`` §2.

This table is an INDEX over objects in the store, not their history: one row
per ``(artifact, query name)``, pointing at the single object under
``artifacts/{id}/data/{name}.json`` that a refresh overwrites in place. So
:meth:`upsert` is the only write, and it takes the caller's ``conn``: a
shared refresh writes every query's object and then all their rows in ONE
transaction, so a reader never sees a half-refreshed set of queries.

``generation`` is the fencing token. A refresh reads
:meth:`latest_generation`, claims the next one, and its upsert is guarded so
a slow worker whose run was superseded writes nothing rather than
resurrecting a stale result over a newer one.
"""

from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_COLS = (
    "publication_id, query_name, generation, version_number, queries_hash, object_key, row_count, bytes, "
    "columns, refreshed_at, refreshed_by, last_error, truncated"
)


def _row(mapping: Any) -> dict[str, Any] | None:
    if mapping is None:
        return None
    row = dict(mapping)
    columns = row.get("columns")
    if isinstance(columns, str):
        row["columns"] = json.loads(columns)
    return row


class ArtifactDataPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        """The SQLAlchemy engine, so a refresh can own its transaction."""
        return self._engine

    def get(self, publication_id: str, query_name: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLS} FROM artifact_data_snapshots "
                        "WHERE publication_id = :pid AND query_name = :name"
                    ),
                    {"pid": publication_id, "name": query_name},
                )
                .mappings()
                .first()
            )
        return _row(row)

    def list(self, publication_id: str) -> list[dict[str, Any]]:
        """Every current snapshot for one artifact, in query-name order."""
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLS} FROM artifact_data_snapshots WHERE publication_id = :pid ORDER BY query_name"
                    ),
                    {"pid": publication_id},
                )
                .mappings()
                .all()
            )
        return [r for r in (_row(m) for m in rows) if r is not None]

    def upsert(
        self,
        conn: Connection,
        *,
        publication_id: str,
        query_name: str,
        generation: int,
        version_number: int,
        queries_hash: str,
        object_key: str,
        row_count: int,
        bytes: int,
        columns: list[Any] | None,
        refreshed_by: str | None,
        last_error: str | None = None,
        truncated: bool = False,
    ) -> dict[str, Any]:
        """Write one query's current snapshot, in the caller's transaction.

        ``refreshed_at`` is always ``current_timestamp``: it records when the
        refresh actually ran, which is the only thing "data as of …" in the
        reader chrome may be derived from, so it is deliberately not a
        parameter a caller could backdate.

        A failed query still writes a row — with ``last_error`` set and the
        previous ``object_key``/``row_count`` carried by the caller — so the
        document keeps showing its last good data next to an honest "the last
        refresh failed", instead of either going blank or lying about age.
        """
        row = (
            conn.execute(
                sa.text(
                    """
                    INSERT INTO artifact_data_snapshots
                      (publication_id, query_name, generation, version_number, queries_hash, object_key,
                       row_count, bytes, columns, refreshed_at, refreshed_by, last_error, truncated)
                    VALUES
                      (:pid, :name, :gen, :ver, :qh, :key, :rows, :bytes, CAST(:cols AS JSONB),
                       current_timestamp, :by, :err, :trunc)
                    ON CONFLICT (publication_id, query_name) DO UPDATE SET
                       generation = EXCLUDED.generation,
                       version_number = EXCLUDED.version_number,
                       queries_hash = EXCLUDED.queries_hash,
                       object_key = EXCLUDED.object_key,
                       row_count = EXCLUDED.row_count,
                       bytes = EXCLUDED.bytes,
                       columns = EXCLUDED.columns,
                       refreshed_at = EXCLUDED.refreshed_at,
                       refreshed_by = EXCLUDED.refreshed_by,
                       last_error = EXCLUDED.last_error,
                       truncated = EXCLUDED.truncated
                    RETURNING """
                    + _COLS
                ),
                {
                    "pid": publication_id,
                    "name": query_name,
                    "gen": generation,
                    "ver": version_number,
                    "qh": queries_hash,
                    "key": object_key,
                    "rows": row_count,
                    "bytes": bytes,
                    "cols": json.dumps(columns) if columns is not None else None,
                    "by": refreshed_by,
                    "err": last_error,
                    "trunc": truncated,
                },
            )
            .mappings()
            .one()
        )
        return _row(row)  # type: ignore[return-value]

    def latest_generation(self, publication_id: str, *, conn: Connection | None = None) -> int:
        """The highest generation any of this artifact's snapshots carries.

        ``0`` when the artifact has never been refreshed, so a first refresh
        claiming ``latest + 1`` starts at 1 and "generation 0" unambiguously
        means "no data yet".

        ``conn`` lets the refresh re-read this INSIDE the transaction that is
        about to write — the fencing check is only worth anything if the read
        and the write see the same snapshot of the table.
        """
        sql = sa.text("SELECT MAX(generation) FROM artifact_data_snapshots WHERE publication_id = :pid")
        if conn is not None:
            return int(conn.execute(sql, {"pid": publication_id}).scalar() or 0)
        with self._engine.connect() as own:
            return int(own.execute(sql, {"pid": publication_id}).scalar() or 0)

    def delete_for(self, publication_id: str) -> list[str]:
        """Drop every snapshot row for an artifact, returning its object keys.

        The keys come back for the SAME reason ``publications_pg.delete``
        returns version keys: the caller enqueues them on the blob-deletion
        outbox inside the same transaction, so a crash can only orphan a blob
        (which the reconcile pass finds), never leave a live row pointing at
        content that is already gone.
        """
        with self._engine.begin() as conn:
            rows = (
                conn.execute(
                    sa.text("DELETE FROM artifact_data_snapshots WHERE publication_id = :pid RETURNING object_key"),
                    {"pid": publication_id},
                )
                .scalars()
                .all()
            )
        return [key for key in rows if key]
