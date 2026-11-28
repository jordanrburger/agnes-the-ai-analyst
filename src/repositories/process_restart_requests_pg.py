"""Postgres repository for ``process_restart_requests`` — admin-triggered
restarts of Agnes's own processes (design
``docs/superpowers/specs/2026-09-29-admin-process-restart-design.md``).

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline").
There is deliberately no DuckDB sibling: resolving
``src.repositories.process_restart_requests_repo()`` on a DuckDB-backed
instance raises :class:`src.repositories.RequiresPostgresBackend`, which the
app-wide handler answers with a typed ``501``.
"""

from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.process_restart import (
    OUTCOME_RETURNED,
    TARGET_SCHEDULER,
    TURN_LOOKBACK_SECONDS,
    awaits_return,
    turn_held_by_other,
)

# One key for every restart request: the cooldown check and the insert are
# serialised across processes, so two concurrent clicks cannot both pass.
_ADVISORY_LOCK_KEY = "agnes.process_restart_requests"
_TURN_LOCK_KEY = "agnes.process_restart_turn"
_LOCK_TIMEOUT = sa.text("SET LOCAL lock_timeout = '2s'")

_COLUMNS = "id, target, lane, requested_by, requested_at, acks"

_APPEND_ACK = sa.text(
    """
    UPDATE process_restart_requests
    SET acks = acks || jsonb_build_array(
        CAST(:entry AS jsonb)
        || jsonb_build_object('acknowledged_at', to_jsonb(clock_timestamp()))
    )
    WHERE id = :id
    """
)


def _append_ack(conn: Connection, request_id: int, entry: dict[str, Any]) -> int:
    return conn.execute(_APPEND_ACK, {"id": request_id, "entry": json.dumps(entry)}).rowcount or 0


def _row(row: Any) -> dict[str, Any]:
    requested_at = row.requested_at
    return {
        "id": int(row.id),
        "target": row.target,
        "lane": row.lane,
        "requested_by": row.requested_by,
        "requested_at": requested_at.isoformat() if requested_at is not None else None,
        "acks": list(row.acks or []),
    }


class ProcessRestartRequestsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def create(
        self, *, target: str, lane: str | None, requested_by: str, cooldown_seconds: int
    ) -> tuple[dict[str, Any] | None, int]:
        """Insert a request unless one for the same ``(target, lane)`` was
        made within ``cooldown_seconds``.

        Returns ``(row, 0)`` on insert, ``(None, retry_after_seconds)`` when
        the cooldown refused it. Ages are measured on the database clock.
        """
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": _ADVISORY_LOCK_KEY})
            age = conn.execute(
                sa.text(
                    """
                    SELECT EXTRACT(EPOCH FROM (CURRENT_TIMESTAMP - max(requested_at)))
                    FROM process_restart_requests
                    WHERE target = :target AND lane IS NOT DISTINCT FROM :lane
                    """
                ),
                {"target": target, "lane": lane},
            ).scalar()
            if age is not None and float(age) < cooldown_seconds:
                return None, max(1, int(cooldown_seconds - float(age) + 0.999))
            row = conn.execute(
                sa.text(
                    f"""
                    INSERT INTO process_restart_requests (target, lane, requested_by)
                    VALUES (:target, :lane, :requested_by)
                    RETURNING {_COLUMNS}
                    """
                ),
                {"target": target, "lane": lane, "requested_by": requested_by},
            ).one()
        return _row(row), 0

    def latest_id(self) -> int:
        """The newest request id, ``0`` when there is none — the baseline a
        process reads at start."""
        with self._engine.connect() as conn:
            value = conn.execute(sa.text("SELECT COALESCE(max(id), 0) FROM process_restart_requests")).scalar()
        return int(value or 0)

    def list_after(self, after_id: int, *, limit: int = 100) -> list[dict[str, Any]]:
        """Requests with ``id > after_id``, oldest first."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(f"SELECT {_COLUMNS} FROM process_restart_requests WHERE id > :after ORDER BY id LIMIT :limit"),
                {"after": after_id, "limit": limit},
            ).all()
        return [_row(r) for r in rows]

    def latest_for_target(self, target: str, *, after_id: int = 0) -> dict[str, Any] | None:
        """The newest request for ``target`` with ``id > after_id``."""
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    f"""
                    SELECT {_COLUMNS} FROM process_restart_requests
                    WHERE target = :target AND id > :after
                    ORDER BY id DESC LIMIT 1
                    """
                ),
                {"target": target, "after": after_id},
            ).first()
        return _row(row) if row is not None else None

    def get(self, request_id: int) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(f"SELECT {_COLUMNS} FROM process_restart_requests WHERE id = :id"), {"id": request_id}
            ).first()
        return _row(row) if row is not None else None

    def list_recent(self, *, limit: int = 20) -> list[dict[str, Any]]:
        """Newest first."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(f"SELECT {_COLUMNS} FROM process_restart_requests ORDER BY id DESC LIMIT :limit"),
                {"limit": limit},
            ).all()
        return [_row(r) for r in rows]

    def ack(self, request_id: int, entry: dict[str, Any]) -> bool:
        """Append one process's answer (``acknowledged_at`` stamped by the
        database). ``False`` when the request does not exist."""
        with self._engine.begin() as conn:
            return _append_ack(conn, request_id, entry) > 0

    def claim_turn(self, request_id: int, entry: dict[str, Any], *, turn_timeout_seconds: float) -> bool | None:
        """Append ``entry`` (a ``restarting`` answer) unless another app
        process holds the turn on any recent request. A transaction-scoped
        advisory lock serialises claimers; a claimer that finds it taken is
        refused and tries again on its next poll. ``None`` when the request
        does not exist or is too old to be claimed. The scheduler's own
        restarts do not take part."""
        with self._engine.begin() as conn:
            if not conn.execute(
                sa.text("SELECT pg_try_advisory_xact_lock(hashtext(:k))"), {"k": _TURN_LOCK_KEY}
            ).scalar():
                return False
            conn.execute(_LOCK_TIMEOUT)
            claimable = conn.execute(
                sa.text(
                    """
                    SELECT 1 FROM process_restart_requests
                    WHERE id = :id AND requested_at > clock_timestamp() - make_interval(secs => :max_age)
                    FOR UPDATE
                    """
                ),
                {"id": request_id, "max_age": TURN_LOOKBACK_SECONDS - 2 * turn_timeout_seconds},
            ).first()
            if claimable is None:
                return None
            rows = conn.execute(
                sa.text(
                    """
                    SELECT acks, clock_timestamp() AS now FROM process_restart_requests
                    WHERE requested_at > clock_timestamp() - make_interval(secs => :lookback)
                      AND target <> :scheduler
                    """
                ),
                {"lookback": TURN_LOOKBACK_SECONDS, "scheduler": TARGET_SCHEDULER},
            ).all()
            if any(
                turn_held_by_other(list(r.acks or []), entry["process_id"], now=r.now, timeout_s=turn_timeout_seconds)
                for r in rows
            ):
                return False
            appended = conn.execute(
                sa.text(
                    """
                    UPDATE process_restart_requests
                    SET acks = acks || jsonb_build_array(
                        CAST(:entry AS jsonb)
                        || jsonb_build_object('acknowledged_at', to_jsonb(clock_timestamp()))
                    )
                    WHERE id = :id AND requested_at > clock_timestamp() - make_interval(secs => :max_age)
                    """
                ),
                {
                    "id": request_id,
                    "entry": json.dumps(entry),
                    "max_age": TURN_LOOKBACK_SECONDS - 2 * turn_timeout_seconds,
                },
            ).rowcount
        return True if appended else None

    def report_returned(self, process_id: str) -> list[int]:
        """Answer ``returned`` on every recent request where ``process_id``
        took its turn and has not answered since; returns their ids."""
        with self._engine.begin() as conn:
            conn.execute(_LOCK_TIMEOUT)
            rows = conn.execute(
                sa.text(
                    """
                    SELECT id, acks FROM process_restart_requests
                    WHERE requested_at > clock_timestamp() - make_interval(secs => :lookback)
                    ORDER BY id
                    """
                ),
                {"lookback": TURN_LOOKBACK_SECONDS},
            ).all()
            ids = [int(r.id) for r in rows if awaits_return(list(r.acks or []), process_id)]
            for request_id in ids:
                _append_ack(conn, request_id, {"process_id": process_id, "outcome": OUTCOME_RETURNED})
        return ids
