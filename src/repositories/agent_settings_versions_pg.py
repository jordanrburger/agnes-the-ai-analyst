from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_SETUP_LOCK_SLOTS = threading.BoundedSemaphore(15)
_SETUP_LOCK_CONNECT_TIMEOUT_S = 5


class SetupBusy(Exception):
    pass


class AgentSettingsVersionsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @contextmanager
    def setup_lock(self, agent_id: str) -> Iterator[None]:
        if not _SETUP_LOCK_SLOTS.acquire(blocking=False):
            raise SetupBusy(agent_id)
        try:
            lock_engine = sa.create_engine(
                self._engine.url,
                poolclass=sa.pool.NullPool,
                connect_args={"connect_timeout": _SETUP_LOCK_CONNECT_TIMEOUT_S},
            )
            try:
                try:
                    conn = lock_engine.connect()
                except sa.exc.DBAPIError as exc:
                    raise SetupBusy(agent_id) from exc
                with conn, conn.begin():
                    held = conn.execute(
                        sa.text("SELECT pg_try_advisory_xact_lock(hashtextextended(:k, 0))"),
                        {"k": f"agent-self-setup:{agent_id}"},
                    ).scalar()
                    if not held:
                        raise SetupBusy(agent_id)
                    yield
            finally:
                lock_engine.dispose()
        finally:
            _SETUP_LOCK_SLOTS.release()

    def save(self, agent_id: str, snapshot: dict[str, Any], *, by_user_id: str | None, reason: str) -> dict[str, Any]:
        row_id = str(uuid4())
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM agent_settings_versions WHERE agent_id = :a"), {"a": agent_id})
            conn.execute(
                sa.text(
                    "INSERT INTO agent_settings_versions "
                    "(id, agent_id, snapshot_json, replaced_by_user_id, reason, created_at) "
                    "VALUES (:id, :a, :snap, :by, :reason, :now)"
                ),
                {
                    "id": row_id,
                    "a": agent_id,
                    "snap": json.dumps(snapshot, ensure_ascii=False, default=str),
                    "by": by_user_id,
                    "reason": reason,
                    "now": now,
                },
            )
        return {"id": row_id, "agent_id": agent_id, "snapshot": snapshot, "reason": reason, "created_at": now}

    def get_latest(self, agent_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT id, agent_id, snapshot_json, replaced_by_user_id, reason, created_at "
                        "FROM agent_settings_versions WHERE agent_id = :a ORDER BY created_at DESC LIMIT 1"
                    ),
                    {"a": agent_id},
                )
                .mappings()
                .first()
            )
        if row is None:
            return None
        out = dict(row)
        out["snapshot"] = json.loads(out.pop("snapshot_json") or "{}")
        return out

    def delete(self, row_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM agent_settings_versions WHERE id = :id"), {"id": row_id})

    def get_priorities(self, agent_id: str) -> str:
        with self._engine.connect() as conn:
            value = conn.execute(
                sa.text("SELECT body FROM agent_priorities WHERE agent_id = :a"), {"a": agent_id}
            ).scalar()
        return str(value or "")

    def set_priorities(self, agent_id: str, text: str) -> None:
        with self._engine.begin() as conn:
            if not text.strip():
                conn.execute(sa.text("DELETE FROM agent_priorities WHERE agent_id = :a"), {"a": agent_id})
                return
            conn.execute(
                sa.text(
                    "INSERT INTO agent_priorities (agent_id, body, updated_at) VALUES (:a, :t, CURRENT_TIMESTAMP) "
                    "ON CONFLICT (agent_id) DO UPDATE SET body = EXCLUDED.body, updated_at = EXCLUDED.updated_at"
                ),
                {"a": agent_id, "t": text},
            )
