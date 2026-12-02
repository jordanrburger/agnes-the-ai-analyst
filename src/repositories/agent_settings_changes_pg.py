from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.db_pg import create_pg_engine

_COLUMNS = (
    "id, agent_id, owner_user_id, session_id, status, origin, critical, patch, before, "
    "created_at, expires_at, decided_at, decided_by_user_id"
)


LOCK_POOL_SIZE = 4
LOCK_POOL_WAIT_SECONDS = 2
FENCE_POOL_SIZE = 8
FENCE_POOL_OVERFLOW = 24
USE_FENCE_TIMEOUT_MS = 2000
_LOCK_NOT_AVAILABLE = "55P03"
_lock_engines: dict[tuple[str, str], Engine] = {}
_lock_engines_guard = threading.Lock()


class AgentLockBusy(Exception):
    pass


class AgentFencePoolExhausted(AgentLockBusy):
    pass


def _pooled_engine(engine: Engine, name: str, pool_size: int, max_overflow: int) -> Engine:
    key = (name, engine.url.render_as_string(hide_password=False))
    with _lock_engines_guard:
        if key not in _lock_engines:
            _lock_engines[key] = create_pg_engine(
                engine.url,
                pool_size=pool_size,
                max_overflow=max_overflow,
                pool_timeout=LOCK_POOL_WAIT_SECONDS,
                pool_pre_ping=True,
            )
        return _lock_engines[key]


def _lock_engine(engine: Engine) -> Engine:
    return _pooled_engine(engine, "settings-lock", LOCK_POOL_SIZE, 0)


def _fence_engine(engine: Engine) -> Engine:
    return _pooled_engine(engine, "agent-use-fence", FENCE_POOL_SIZE, FENCE_POOL_OVERFLOW)


def _unlock(conn: sa.Connection, statement: str, key: dict[str, str]) -> None:
    try:
        conn.execute(sa.text(statement), key)
        conn.commit()
    except BaseException:
        conn.invalidate()
        raise


def _wait_for_lock(conn: sa.Connection, agent_id: str, key: dict[str, str]) -> None:
    conn.execute(sa.text("SELECT set_config('lock_timeout', :t, false)"), {"t": f"{USE_FENCE_TIMEOUT_MS}ms"})
    conn.commit()
    try:
        conn.execute(sa.text("SELECT pg_advisory_lock(hashtext(:k))"), key)
    except sa.exc.OperationalError as exc:
        conn.rollback()
        if getattr(exc.orig, "sqlstate", None) != _LOCK_NOT_AVAILABLE:
            raise
        raise AgentLockBusy(agent_id) from exc


def _decode(row: Any, now: datetime) -> dict[str, Any] | None:
    if row is None:
        return None
    out = dict(row)
    for key in ("patch", "before"):
        if isinstance(out.get(key), str):
            out[key] = json.loads(out[key])
    if out["status"] == "pending" and out.get("expires_at") is not None and out["expires_at"] <= now:
        out["status"] = "expired"
    return out


class AgentSettingsChangesPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @contextmanager
    def agent_lock(self, agent_id: str) -> Iterator[None]:
        key = {"k": f"settings-changes-apply:{agent_id}"}
        try:
            conn = _lock_engine(self._engine).connect()
        except sa.exc.TimeoutError as exc:
            raise AgentLockBusy(agent_id) from exc
        try:
            acquired = conn.execute(sa.text("SELECT pg_try_advisory_lock(hashtext(:k))"), key).scalar()
            conn.commit()
            if not acquired:
                raise AgentLockBusy(agent_id)
            try:
                yield
            finally:
                _unlock(conn, "SELECT pg_advisory_unlock(hashtext(:k))", key)
        finally:
            conn.close()

    @contextmanager
    def agent_use_fence(self, agent_id: str, *, exclusive: bool) -> Iterator[None]:
        key = {"k": f"agent-use:{agent_id}"}
        mode = "" if exclusive else "_shared"
        try:
            conn = _fence_engine(self._engine).connect()
        except sa.exc.TimeoutError as exc:
            raise AgentFencePoolExhausted(agent_id) from exc
        try:
            if exclusive:
                _wait_for_lock(conn, agent_id, key)
            elif not conn.execute(sa.text("SELECT pg_try_advisory_lock_shared(hashtext(:k))"), key).scalar():
                conn.rollback()
                raise AgentLockBusy(agent_id)
            conn.commit()
            try:
                yield
            finally:
                _unlock(conn, f"SELECT pg_advisory_unlock{mode}(hashtext(:k))", key)
        finally:
            conn.close()

    def create(
        self,
        *,
        max_pending: int | None = None,
        id: str,
        agent_id: str,
        owner_user_id: str,
        session_id: str | None,
        status: str,
        origin: str,
        critical: bool,
        patch: dict[str, Any],
        before: dict[str, Any],
        expires_at: datetime | None,
    ) -> dict[str, Any] | None:
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            if max_pending is not None:
                conn.execute(
                    sa.text("SELECT pg_advisory_xact_lock(hashtext(:a))"), {"a": f"settings-changes:{agent_id}"}
                )
                pending = conn.execute(
                    sa.text(
                        "SELECT count(*) FROM agent_settings_changes "
                        "WHERE agent_id = :a AND status = 'pending' AND (expires_at IS NULL OR expires_at > :now)"
                    ),
                    {"a": agent_id, "now": now},
                ).scalar()
                existing = (
                    conn.execute(
                        sa.text(
                            f"SELECT {_COLUMNS} FROM agent_settings_changes "
                            "WHERE agent_id = :a AND status = 'pending' AND session_id IS NOT DISTINCT FROM :s "
                            "AND patch = CAST(:patch AS jsonb) AND before = CAST(:before AS jsonb) AND expires_at > :now "
                            "ORDER BY created_at DESC LIMIT 1"
                        ),
                        {
                            "a": agent_id,
                            "s": session_id,
                            "patch": json.dumps(patch, ensure_ascii=False, default=str),
                            "before": json.dumps(before, ensure_ascii=False, default=str),
                            "now": now,
                        },
                    )
                    .mappings()
                    .first()
                )
                if existing is not None:
                    return {**(_decode(existing, now) or {}), "reused": True}
                if int(pending or 0) >= max_pending:
                    return None
            row = (
                conn.execute(
                    sa.text(
                        "INSERT INTO agent_settings_changes "
                        "(id, agent_id, owner_user_id, session_id, status, origin, critical, patch, before, "
                        "created_at, expires_at, decided_at, decided_by_user_id) "
                        "VALUES (:id, :agent_id, :owner, :session_id, :status, :origin, :critical, "
                        "CAST(:patch AS jsonb), CAST(:before AS jsonb), :now, :expires_at, "
                        ":decided_at, :decided_by) "
                        f"RETURNING {_COLUMNS}"
                    ),
                    {
                        "id": id,
                        "agent_id": agent_id,
                        "owner": owner_user_id,
                        "session_id": session_id,
                        "status": status,
                        "origin": origin,
                        "critical": critical,
                        "patch": json.dumps(patch, ensure_ascii=False, default=str),
                        "before": json.dumps(before, ensure_ascii=False, default=str),
                        "now": now,
                        "expires_at": expires_at,
                        "decided_at": now if status == "applying" else None,
                        "decided_by": owner_user_id if status == "applying" else None,
                    },
                )
                .mappings()
                .first()
            )
        decoded = _decode(row, now)
        assert decoded is not None
        return decoded

    def get(self, change_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(f"SELECT {_COLUMNS} FROM agent_settings_changes WHERE id = :id"), {"id": change_id}
                )
                .mappings()
                .first()
            )
        return _decode(row, datetime.now(UTC))

    def list_for_owner(
        self,
        owner_user_id: str,
        *,
        agent_id: str | None = None,
        status: str | None = None,
        after_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        now = datetime.now(UTC)
        where = ["owner_user_id = :owner"]
        params: dict[str, Any] = {"owner": owner_user_id, "now": now, "n": int(limit)}
        if agent_id:
            where.append("agent_id = :agent")
            params["agent"] = agent_id
        if status == "pending":
            where.append("status = 'pending' AND (expires_at IS NULL OR expires_at > :now)")
        elif status == "expired":
            where.append("status = 'pending' AND expires_at <= :now")
        elif status:
            where.append("status = :status")
            params["status"] = status
        if after_id:
            where.append(
                "(created_at, id) < (SELECT created_at, id FROM agent_settings_changes WHERE id = :after "
                "AND owner_user_id = :owner)"
            )
            params["after"] = after_id
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM agent_settings_changes WHERE {' AND '.join(where)} "
                        "ORDER BY created_at DESC, id DESC LIMIT :n"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        return [row for row in (_decode(row, now) for row in rows) if row is not None]

    def proposals_in_session(self, session_id: str, since: datetime) -> list[dict[str, Any]]:
        now = datetime.now(UTC)
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM agent_settings_changes "
                        "WHERE session_id = :s AND expires_at IS NOT NULL "
                        "AND created_at >= :since ORDER BY created_at, id"
                    ),
                    {"s": session_id, "since": since},
                )
                .mappings()
                .all()
            )
        return [row for row in (_decode(row, now) for row in rows) if row is not None]

    def transition(
        self,
        change_id: str,
        from_status: str,
        to_status: str,
        by_user_id: str,
        patch: dict[str, Any] | None = None,
        before: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "UPDATE agent_settings_changes SET status = :to, decided_at = :now, decided_by_user_id = :by, "
                        "patch = COALESCE(CAST(:patch AS jsonb), patch), before = COALESCE(CAST(:before AS jsonb), before) "
                        "WHERE id = :id AND status = :from "
                        "AND (:from <> 'pending' OR expires_at IS NULL OR expires_at > :now) "
                        f"RETURNING {_COLUMNS}"
                    ),
                    {
                        "id": change_id,
                        "from": from_status,
                        "to": to_status,
                        "now": now,
                        "by": by_user_id,
                        "patch": None if patch is None else json.dumps(patch, ensure_ascii=False, default=str),
                        "before": None if before is None else json.dumps(before, ensure_ascii=False, default=str),
                    },
                )
                .mappings()
                .first()
            )
        return _decode(row, now)

    def restore_status(self, change_id: str, status: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE agent_settings_changes SET status = :s WHERE id = :id"),
                {"id": change_id, "s": status},
            )
