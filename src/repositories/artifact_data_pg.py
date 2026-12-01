"""Artifact live-data snapshots — POSTGRES-ONLY repository (A3 ratchet).

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
no DuckDB sibling; registered ``PG``-only in
:data:`src.repositories._REGISTRY`; resolving it on a DuckDB-backed instance
raises :class:`src.repositories.RequiresPostgresBackend` (a typed ``501`` at
the API). Schema: migration ``0154_artifacts_live_data``, model
``src.models.artifacts.ArtifactDataSnapshot``. Spec:
``docs/superpowers/specs/2026-09-22-artifacts-wave2-design.md`` §2.

This table is an INDEX over objects in the store, not their history: one row
per ``(artifact, query name)``, pointing at the object the last successful
refresh wrote. Objects are immutable and run-qualified
(``artifacts/{id}/data/g{generation}.{run}/{name}.json``), so a superseded
refresh can never overwrite what a winner published; the row is what makes
one of them current, and the reconcile pass sweeps the rest. So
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
    "artifact_id, query_name, generation, version_number, queries_hash, object_key, row_count, bytes, "
    "columns, refreshed_at, refreshed_by, last_error, truncated, last_attempt_at, data_generation, source_bases, result_id, evidence, "
    "source_tables, result_duration_ms, last_attempt_duration_ms, last_attempt_status"
)


def _row(mapping: Any) -> dict[str, Any] | None:
    if mapping is None:
        return None
    row = dict(mapping)
    for key in ("columns", "source_bases", "evidence"):
        value = row.get(key)
        if isinstance(value, str):
            row[key] = json.loads(value)
    return row


class ArtifactDataPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        """The SQLAlchemy engine, so a refresh can own its transaction."""
        return self._engine

    def get(self, artifact_id: str, query_name: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLS} FROM artifact_data_snapshots WHERE artifact_id = :pid AND query_name = :name"
                    ),
                    {"pid": artifact_id, "name": query_name},
                )
                .mappings()
                .first()
            )
        return _row(row)

    def list(self, artifact_id: str) -> list[dict[str, Any]]:
        """Every current snapshot for one artifact, in query-name order."""
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLS} FROM artifact_data_snapshots WHERE artifact_id = :pid ORDER BY query_name"
                    ),
                    {"pid": artifact_id},
                )
                .mappings()
                .all()
            )
        return [r for r in (_row(m) for m in rows) if r is not None]

    def upsert(
        self,
        conn: Connection,
        *,
        artifact_id: str,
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
        succeeded: bool = True,
        data_generation: int = 0,
        source_bases: list[Any] | None = None,
        result_id: str | None = None,
        evidence: dict[str, Any] | None = None,
        source_tables: list[str] | None = None,
        result_duration_ms: int | None = None,
        last_attempt_duration_ms: int | None = None,
        last_attempt_status: str | None = None,
    ) -> dict[str, Any]:
        """Write one query's current snapshot, in the caller's transaction.

        ``refreshed_at`` is the last SUCCESSFUL refresh and is never a
        parameter a caller could backdate: a success stamps
        ``current_timestamp``, a failure (``succeeded=False``) keeps the
        stored value — NULL when no run ever succeeded. ``last_attempt_at``
        is stamped on every write. "Data as of …" in the reader chrome and
        the refresh cadence both derive from ``refreshed_at``, so a failed
        retry neither makes stale rows look fresh nor blocks the next retry.

        A failed query still writes a row — with ``last_error`` set and the
        previous ``object_key``/``row_count`` carried by the caller — so the
        document keeps showing its last good data next to an honest "the last
        refresh failed", instead of either going blank or lying about age.
        A failure keeps ``refreshed_at`` only while it carries that same
        object forward; one that carries nothing (no prior result under the
        current authority, or an authorization failure) clears it.

        ``refreshed_by`` and ``data_generation`` always describe THIS write:
        together they are the authority the row answers for, and the service
        serves a row only while both still match the artifact.
        """
        row = (
            conn.execute(
                sa.text(
                    """
                    INSERT INTO artifact_data_snapshots
                      (artifact_id, query_name, generation, version_number, queries_hash, object_key,
                       row_count, bytes, columns, refreshed_at, refreshed_by, last_error, truncated,
                       last_attempt_at, data_generation, source_bases, result_id, evidence, source_tables,
                       result_duration_ms, last_attempt_duration_ms, last_attempt_status)
                    VALUES
                      (:pid, :name, :gen, :ver, :qh, :key, :rows, :bytes, CAST(:cols AS JSONB),
                       CASE WHEN CAST(:ok AS BOOLEAN) THEN current_timestamp END, :by, :err, :trunc,
                       current_timestamp, :sg, CAST(:bases AS JSONB), :rid, CAST(:evidence AS JSONB),
                       CAST(:tables AS JSONB), CASE WHEN CAST(:ok AS BOOLEAN) THEN CAST(:result_ms AS INTEGER) END,
                       :attempt_ms, :attempt_status)
                    ON CONFLICT (artifact_id, query_name) DO UPDATE SET
                       generation = EXCLUDED.generation,
                       version_number = EXCLUDED.version_number,
                       queries_hash = EXCLUDED.queries_hash,
                       object_key = EXCLUDED.object_key,
                       row_count = EXCLUDED.row_count,
                       bytes = EXCLUDED.bytes,
                       columns = EXCLUDED.columns,
                       refreshed_at = CASE
                           WHEN CAST(:ok AS BOOLEAN) THEN EXCLUDED.refreshed_at
                           WHEN EXCLUDED.object_key <> ''
                                AND EXCLUDED.object_key = artifact_data_snapshots.object_key
                           THEN artifact_data_snapshots.refreshed_at
                       END,
                       refreshed_by = EXCLUDED.refreshed_by,
                       last_error = EXCLUDED.last_error,
                       truncated = EXCLUDED.truncated,
                       last_attempt_at = EXCLUDED.last_attempt_at,
                       data_generation = EXCLUDED.data_generation,
                       source_bases = EXCLUDED.source_bases,
                       result_id = EXCLUDED.result_id,
                       evidence = EXCLUDED.evidence,
                       source_tables = EXCLUDED.source_tables,
                       result_duration_ms = CASE
                           WHEN CAST(:ok AS BOOLEAN) THEN EXCLUDED.result_duration_ms
                           WHEN EXCLUDED.object_key <> ''
                                AND EXCLUDED.object_key = artifact_data_snapshots.object_key
                           THEN artifact_data_snapshots.result_duration_ms
                       END,
                       last_attempt_duration_ms = EXCLUDED.last_attempt_duration_ms,
                       last_attempt_status = EXCLUDED.last_attempt_status
                    RETURNING """
                    + _COLS
                ),
                {
                    "pid": artifact_id,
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
                    "ok": succeeded,
                    "sg": int(data_generation),
                    "bases": json.dumps(source_bases) if source_bases is not None else None,
                    "rid": result_id,
                    "evidence": json.dumps(evidence) if evidence is not None else None,
                    "tables": json.dumps(source_tables) if source_tables is not None else None,
                    "result_ms": result_duration_ms,
                    "attempt_ms": last_attempt_duration_ms,
                    "attempt_status": last_attempt_status,
                },
            )
            .mappings()
            .one()
        )
        return _row(row)  # type: ignore[return-value]

    def lock_commit(self, conn: Connection, artifact_id: str) -> None:
        """Serialize snapshot commits for one artifact until ``conn`` commits.

        The generation fence (read :meth:`latest_generation`, write only when
        ours is higher) is a check-then-act; under READ COMMITTED two runs
        that claimed the same generation can both read the old maximum before
        either writes, and the later upsert then replaces the earlier result
        at the same generation. A transaction-scoped advisory lock per
        artifact makes the read and the write one step: the second run
        blocks here, then reads the first run's committed rows and abandons.
        """
        conn.execute(
            sa.text("SELECT pg_advisory_xact_lock(hashtext('artifact-data:' || CAST(:pid AS TEXT)))"),
            {"pid": artifact_id},
        )

    def lock_viewer_cache(self, conn: Connection, cache_key: str) -> None:
        """Serialize viewer-mode cache commits for one cache key until
        ``conn`` commits.

        A viewer's result lives in the coordination cache, which has no
        compare-and-set; "keep whichever run started later" is a read, a
        comparison and a write. Holding this transaction-scoped advisory lock
        across all three makes them one step against every other commit for
        the same key, in any process: the lock is released by the commit or
        by the connection's death, never by a timer, so a stalled holder
        cannot lose it between its comparison and its write.
        """
        conn.execute(
            sa.text("SELECT pg_advisory_xact_lock(hashtext('artifact-viewer:' || CAST(:key AS TEXT)))"),
            {"key": cache_key},
        )

    def latest_generation(self, artifact_id: str, *, conn: Connection | None = None) -> int:
        """The highest generation any of this artifact's snapshots carries.

        ``0`` when the artifact has never been refreshed, so a first refresh
        claiming ``latest + 1`` starts at 1 and "generation 0" unambiguously
        means "no data yet".

        ``conn`` lets the refresh re-read this INSIDE the transaction that is
        about to write — the fencing check is only worth anything if the read
        and the write see the same snapshot of the table.
        """
        sql = sa.text("SELECT MAX(generation) FROM artifact_data_snapshots WHERE artifact_id = :pid")
        if conn is not None:
            return int(conn.execute(sql, {"pid": artifact_id}).scalar() or 0)
        with self._engine.connect() as own:
            return int(own.execute(sql, {"pid": artifact_id}).scalar() or 0)

    def delete_for(self, artifact_id: str) -> list[str]:
        """Drop every snapshot row for an artifact, returning its object keys.

        The keys come back for the SAME reason ``artifacts_pg.delete``
        returns version keys: the caller enqueues them on the blob-deletion
        outbox inside the same transaction, so a crash can only orphan a blob
        (which the reconcile pass finds), never leave a live row pointing at
        content that is already gone.
        """
        with self._engine.begin() as conn:
            rows = (
                conn.execute(
                    sa.text("DELETE FROM artifact_data_snapshots WHERE artifact_id = :pid RETURNING object_key"),
                    {"pid": artifact_id},
                )
                .scalars()
                .all()
            )
        return [key for key in rows if key]
