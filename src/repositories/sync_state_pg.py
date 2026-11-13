"""Postgres-backed sync state + history repository.

Mirrors ``src/repositories/sync_state.py``. The upsert in
``update_sync`` uses PG's ``ON CONFLICT (table_id) DO UPDATE`` so the
DuckDB and PG impls converge on identical semantics.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.repositories.sync_state import _deserialize_parts
from src.sync_state_key import (
    KEY_KIND_ID,
    KEY_KIND_NAME,
    KEY_KIND_UNKNOWN,
    REASSIGNED_SNAPSHOT_COLUMNS,
    key_kind_upsert_sql,
    reassigned_snapshot_sql,
)

logger = logging.getLogger(__name__)

#: Advisory-lock namespace for the per-key `sync_state` write serialization
#: in `_claim_row`. Distinct from the registry write lock's 1979
#: (`src/repositories/access_policy_revisions_pg.py`) so writers of the two
#: never wait on each other; both are keyed on `hashtext(<the key>)`, so
#: writers of DIFFERENT keys never do either.
_LOCK_NAMESPACE = 2606


def _status_upsert_snapshot_sql() -> str:
    """The SET-clause fragment `set_error` / `set_skipped` append so a
    reassigned row does not carry the previous table's data forward.

    Both methods PRESERVE the snapshot columns by omitting them, which is
    deliberate (see `SyncStateRepository.set_error`) and correct while the
    row stays the same table's. `reassigned_snapshot_sql` keeps that
    preservation and carves out the one case where it is wrong.
    """
    return ", ".join(f"{col} = {reassigned_snapshot_sql(col)}" for col, _reset in REASSIGNED_SNAPSHOT_COLUMNS)


class SyncStatePgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def _claim_row(self, conn, table_id: str, key_kind: Optional[str]) -> bool:
        """Decide whether this write may touch the row at ``table_id``, and
        prepare the row if it is changing hands. Returns False when the write
        must be dropped entirely.

        Must be called first inside the caller's transaction. It takes a
        transaction-scoped ADVISORY lock on the key, then reads the row, so
        the verdict and the write that follows it are one critical section
        against a concurrent writer of the same key.

        The advisory lock is what makes that true, and ``FOR UPDATE`` alone
        was not: a row lock protects only a row that EXISTS, so two FIRST
        writes to one key — a resolved ``'id'`` writer and a fallback
        ``'name'`` one — both saw no row, both passed, and Postgres then
        serialized them at the primary key with no second verdict. The
        upsert kept the ``'id'`` and took the name writer's snapshot, which
        is the case this whole method exists to prevent (Devin Review on
        #2633). An advisory lock exists whether the row does or not, and
        being transaction-scoped it is released by the commit or rollback
        rather than by this method. It is also cross-process, which the
        api-plus-worker shape of these writers requires.

        Two cases, both #2606 collisions between a table's key and another's
        (Devin Review on #2633):

        **Refusal** — the caller could NOT resolve a registry row (it is on
        the name branch, which is what ``'name'`` means) and the row is
        already claimed as some table's ``'id'``. ``key_kind_upsert_sql``
        keeps the ``'id'``, but everything else in the upsert would still
        land: the live table's hash, timestamp and status replaced by an
        unrelated one's, and readers cannot tell because the provenance they
        check still says ``'id'``. So the write does not happen at all.

        **Reassignment** — the mirror: the caller DID resolve a registry row
        and the existing one is a ``'name'`` orphan's. The row changes hands
        (``key_kind_upsert_sql`` upgrades it, the snapshot columns reset),
        and its ``sync_history`` goes with it. That trail carries no
        provenance of its own, so leaving it would show the previous table's
        runs as the new owner's in the Activity Center and in
        ``get_sync_history``.
        """
        conn.execute(
            sa.text("SELECT pg_advisory_xact_lock(:ns, hashtext(:t))"),
            {"ns": _LOCK_NAMESPACE, "t": table_id},
        )
        prior = conn.execute(
            sa.text("SELECT key_kind FROM sync_state WHERE table_id = :t FOR UPDATE"),
            {"t": table_id},
        ).first()
        if prior is None:
            return True
        prior_kind = prior[0] or KEY_KIND_UNKNOWN

        if key_kind == KEY_KIND_NAME and prior_kind == KEY_KIND_ID:
            logger.warning(
                "sync_state: dropping a name-keyed write to %r — that row belongs to a table "
                "that resolved it as its registry id. The write came from the fallback branch "
                "(no table_registry row carried this name), so it cannot be that table's. "
                "See #2606.",
                table_id,
            )
            return False

        if key_kind == KEY_KIND_ID and prior_kind == KEY_KIND_NAME:
            conn.execute(sa.text("DELETE FROM sync_history WHERE table_id = :t"), {"t": table_id})
            logger.info(
                "sync_state: %r changes hands — a name-keyed row is taken over by the table "
                "that resolves it as its registry id; its snapshot and sync_history go with "
                "the previous owner. See #2606.",
                table_id,
            )
        return True

    def get_table_state(self, table_id: str) -> Optional[Dict[str, Any]]:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM sync_state WHERE table_id = :t"),
                    {"t": table_id},
                )
                .mappings()
                .first()
            )
        return _deserialize_parts(dict(row)) if row else None

    def get_last_sync(self, table_id: str) -> Optional[datetime]:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT last_sync FROM sync_state WHERE table_id = :t"),
                {"t": table_id},
            ).first()
        return row[0] if row else None

    def get_all_states(self) -> List[Dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text("SELECT * FROM sync_state ORDER BY table_id")).mappings().all()
        return [_deserialize_parts(dict(r)) for r in rows]

    def update_sync(
        self,
        table_id: str,
        rows: int,
        file_size_bytes: int,
        hash: str,
        uncompressed_size_bytes: int = 0,
        columns: int = 0,
        status: str = "ok",
        error: Optional[str] = None,
        duration_ms: Optional[int] = None,
        bump_last_sync: bool = True,
        parts: Optional[List[Dict[str, Any]]] = None,
        key_kind: Optional[str] = None,
    ) -> None:
        """Upsert the row's sync bookkeeping.

        ``bump_last_sync=False`` records fresh rows/hash/status without
        touching ``last_sync`` (NULL on a first-ever write) — used by the
        filesystem-fallback publish for materialized rows, whose schedule
        gate reads ``last_sync`` and must stay open for same-day retries.

        ``parts`` is the per-partition manifest for a partitioned table — a
        list of ``{path, hash, size_bytes}``. ``None`` (the default) means a
        single-file table and writes SQL NULL (backward compatible).

        ``key_kind`` is the #2606 provenance for ``table_id`` — ``'id'`` when
        the key is a ``table_registry.id``, ``'name'`` when it is the bare
        table name (``src.sync_state_key``). ``None`` from a caller that has
        not been taught to thread it writes ``'unknown'``, which reads back
        as the legacy id-first/name-second resolution rather than as a claim.
        On conflict it moves only upwards — see
        :func:`src.sync_state_key.key_kind_upsert_sql` — so a row whose
        provenance was indeterminate becomes authoritative at its next sync
        and a resolved claim is never downgraded by a writer that could not
        resolve one. The DuckDB sibling has no such column (A3 ratchet) and
        ignores this argument.
        """
        now = datetime.now(timezone.utc) if bump_last_sync else None
        parts_json = json.dumps(parts) if parts is not None else None
        with self._engine.begin() as conn:
            if not self._claim_row(conn, table_id, key_kind):
                # Neither the state nor the history event is this table's to
                # record — attributing the run would be the same error one
                # table down.
                return
            conn.execute(
                sa.text(
                    """INSERT INTO sync_state
                       (table_id, last_sync, rows, file_size_bytes,
                        uncompressed_size_bytes, columns, hash, parts, status, error,
                        key_kind)
                       VALUES (:table_id, :now, :rows, :fsb, :usb, :cols, :hash,
                               CAST(:parts AS JSONB), :status, :error, :key_kind)
                       ON CONFLICT (table_id) DO UPDATE SET
                         last_sync = """
                    + reassigned_snapshot_sql(
                        "last_sync",
                        keep="COALESCE(EXCLUDED.last_sync, sync_state.last_sync)",
                        # This sync's own timestamp, not NULL: the row is the
                        # new owner's from here, and this write IS its sync.
                        # Under `bump_last_sync=False` it is NULL anyway,
                        # which is the point — the orphan's must not survive.
                        reset="EXCLUDED.last_sync",
                    )
                    + """,
                         rows = EXCLUDED.rows,
                         file_size_bytes = EXCLUDED.file_size_bytes,
                         uncompressed_size_bytes = EXCLUDED.uncompressed_size_bytes,
                         columns = EXCLUDED.columns,
                         hash = EXCLUDED.hash,
                         parts = EXCLUDED.parts,
                         status = EXCLUDED.status,
                         error = EXCLUDED.error,
                         wait_until = NULL,
                         wait_state = NULL,
                         scratch_peak_bytes = """
                    + reassigned_snapshot_sql("scratch_peak_bytes")
                    + """,
                         key_kind = """
                    + key_kind_upsert_sql()
                ),
                {
                    "table_id": table_id,
                    "now": now,
                    "rows": rows,
                    "fsb": file_size_bytes,
                    "usb": uncompressed_size_bytes,
                    "cols": columns,
                    "hash": hash,
                    "parts": parts_json,
                    "status": status,
                    "error": error,
                    "key_kind": key_kind or KEY_KIND_UNKNOWN,
                },
            )
            conn.execute(
                sa.text(
                    """INSERT INTO sync_history
                       (id, table_id, synced_at, rows, duration_ms, status, error)
                       VALUES (:id, :table_id, :now, :rows, :dms, :status, :error)"""
                ),
                {
                    "id": str(uuid.uuid4()),
                    "table_id": table_id,
                    # History rows always carry a real timestamp — `now` is
                    # None when the caller preserves last_sync, but the
                    # history event still happened.
                    "now": now or datetime.now(timezone.utc),
                    "rows": rows,
                    "dms": duration_ms,
                    "status": status,
                    "error": error,
                },
            )

    def get_sync_history(self, table_id: str, limit: int = 10) -> List[Dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """SELECT * FROM sync_history WHERE table_id = :t
                       ORDER BY synced_at DESC LIMIT :limit"""
                    ),
                    {"t": table_id, "limit": limit},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def list_recent(
        self,
        *,
        since: datetime,
        limit: int = 100,
        status: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM sync_history WHERE synced_at >= :since"
        params: Dict[str, Any] = {"since": since, "limit": limit}
        if status is not None:
            sql += " AND status = :status"
            params["status"] = status
        sql += " ORDER BY synced_at DESC LIMIT :limit"
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), params).mappings().all()
        return [dict(r) for r in rows]

    def status_counts_since(self, since: datetime) -> Dict[str, int]:
        """Mirrors ``SyncStateRepository.status_counts_since``."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT status, COUNT(*) FROM sync_history WHERE synced_at >= :since GROUP BY status"),
                {"since": since},
            ).all()
        return {r[0]: int(r[1]) for r in rows}

    def set_error(self, table_id: str, error_message: str, key_kind: Optional[str] = None) -> None:
        """Mirrors ``SyncStateRepository.set_error``.

        ``key_kind`` (#2606) is written on INSERT — this upsert can be the
        first thing that ever creates the row — and on conflict follows the
        same upgrade-only rule as ``update_sync``
        (:func:`src.sync_state_key.key_kind_upsert_sql`).

        It has to. A live table's FIRST failure can land on a primary key an
        orphan already occupies: the caller resolved this table's registry
        row, so it passes ``'id'``, but leaving the row stamped ``'name'``
        means every provenance-aware reader then refuses it and the failure
        is invisible — the table shows "pending" after failing (Devin Review
        on #2633). The orphan's own bookkeeping is already withheld from the
        manifest, so there is nothing of value to preserve under that key.
        The rule is one-way precisely so the reverse cannot happen: a writer
        that could NOT resolve a registry row never downgrades one that did.
        """
        with self._engine.begin() as conn:
            if not self._claim_row(conn, table_id, key_kind):
                return
            conn.execute(
                sa.text(
                    """INSERT INTO sync_state (table_id, status, error, key_kind)
                       VALUES (:t, 'error', :err, :key_kind)
                       ON CONFLICT (table_id) DO UPDATE SET
                         status = 'error',
                         error = EXCLUDED.error,
                         wait_until = NULL,
                         wait_state = NULL,
                         key_kind = """
                    + key_kind_upsert_sql()
                    + ", "
                    + _status_upsert_snapshot_sql()
                ),
                {"t": table_id, "err": error_message, "key_kind": key_kind or KEY_KIND_UNKNOWN},
            )

    def set_skipped(
        self,
        table_id: str,
        reason: str,
        key_kind: Optional[str] = None,
        wait_until: Optional[datetime] = None,
        wait_state: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Mirrors ``SyncStateRepository.set_skipped`` — see its docstring
        for the reasoning (#754) on which skip reasons are worth persisting.

        ``key_kind`` (#2606) follows ``set_error``'s rule exactly: written on
        INSERT, and upgraded (never downgraded) on conflict.
        """
        with self._engine.begin() as conn:
            if not self._claim_row(conn, table_id, key_kind):
                return
            conn.execute(
                sa.text(
                    """INSERT INTO sync_state (table_id, status, error, key_kind, wait_until, wait_state)
                       VALUES (:t, 'skipped', :reason, :key_kind, :wait_until, CAST(:wait_state AS JSONB))
                       ON CONFLICT (table_id) DO UPDATE SET
                         status = 'skipped',
                         error = EXCLUDED.error,
                         wait_until = EXCLUDED.wait_until,
                         wait_state = EXCLUDED.wait_state,
                         key_kind = """
                    + key_kind_upsert_sql()
                    + ", "
                    + _status_upsert_snapshot_sql()
                ),
                {
                    "t": table_id,
                    "reason": reason,
                    "key_kind": key_kind or KEY_KIND_UNKNOWN,
                    "wait_until": wait_until,
                    "wait_state": json.dumps(wait_state) if wait_state is not None else None,
                },
            )

    def merge_wait_state(self, table_ids: List[str], patch: Dict[str, Any]) -> None:
        if not table_ids:
            return
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """UPDATE sync_state
                       SET wait_state = COALESCE(wait_state, CAST('{}' AS JSONB)) || CAST(:patch AS JSONB)
                       WHERE table_id = ANY(:ids) AND status = 'skipped' AND wait_until IS NOT NULL"""
                ),
                {"ids": list(table_ids), "patch": json.dumps(patch)},
            )

    def set_scratch_peak(self, table_id: str, peak_bytes: int) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE sync_state SET scratch_peak_bytes = :peak WHERE table_id = :t"),
                {"t": table_id, "peak": peak_bytes},
            )

    def clear_error(self, table_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """UPDATE sync_state SET status = 'ok', error = ''
                       WHERE table_id = :t AND status = 'error'"""
                ),
                {"t": table_id},
            )

    def clear_for_table(self, table_id: str) -> int:
        """Drop all sync_state + sync_history rows for `table_id`, returning
        the number of sync_state rows removed.

        Mirrors ``SyncStateRepository.clear_for_table``. Both deletes run in
        one transaction; the returned count is the sync_state delete's
        rowcount.
        """
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("DELETE FROM sync_history WHERE table_id = :t"),
                {"t": table_id},
            )
            result = conn.execute(
                sa.text("DELETE FROM sync_state WHERE table_id = :t"),
                {"t": table_id},
            )
        return result.rowcount

    def prune_history_older_than(self, days: int) -> int:
        """Mirrors ``SyncStateRepository.prune_history_older_than``."""
        with self._engine.begin() as conn:
            rows = conn.execute(
                sa.text(
                    "DELETE FROM sync_history "
                    "WHERE synced_at < (CURRENT_TIMESTAMP - (:days * INTERVAL '1 day')) "
                    "RETURNING 1"
                ),
                {"days": days},
            ).all()
        return len(rows)
