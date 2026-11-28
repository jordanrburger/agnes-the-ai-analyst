from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.push.statuses import ALERT_EVERYTHING, CAPABILITY_STRUCTURED

_COLUMNS = (
    "id, user_id, token_jti, platform, topic, environment, binding_generation, "
    "created_at, bound_at, last_seen_at, disabled_at, disabled_reason, capabilities, alert_level"
)


class DeviceCapExceeded(Exception):
    pass


class PushDevicesPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def register(
        self,
        *,
        user_id: str,
        token_jti: str,
        topic: str,
        environment: str,
        device_token: str,
        max_active: int,
        capabilities: Sequence[str] = (),
        alert_level: str | None = None,
    ) -> dict[str, Any]:
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
                {"k": f"push-device:{topic}:{environment}:{device_token}"},
            )
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"push-user:{user_id}"}
            )
            existing = conn.execute(
                sa.text(
                    "SELECT id, user_id, binding_generation FROM push_devices "
                    "WHERE topic = :t AND environment = :e AND device_token = :d AND disabled_at IS NULL "
                    "FOR UPDATE"
                ),
                {"t": topic, "e": environment, "d": device_token},
            ).first()
            if existing is not None and existing.user_id == user_id:
                stored = conn.execute(
                    sa.text(
                        "UPDATE push_devices SET token_jti = :jti, bound_at = :now, last_seen_at = :now, "
                        "capabilities = CAST(:caps AS text[]), "
                        "alert_level = COALESCE(CAST(:level AS text), alert_level) WHERE id = :id RETURNING alert_level"
                    ),
                    {
                        "jti": token_jti,
                        "now": now,
                        "id": existing.id,
                        "caps": list(capabilities),
                        "level": alert_level,
                    },
                ).scalar_one()
                return {
                    "id": existing.id,
                    "binding_generation": existing.binding_generation,
                    "rebound": False,
                    "alert_level": stored,
                }
            level = alert_level or ALERT_EVERYTHING
            active = conn.execute(
                sa.text("SELECT count(*) FROM push_devices WHERE user_id = :u AND disabled_at IS NULL"),
                {"u": user_id},
            ).scalar()
            if int(active or 0) >= max_active:
                raise DeviceCapExceeded()
            if existing is not None:
                generation = existing.binding_generation + 1
                conn.execute(
                    sa.text(
                        "UPDATE push_devices SET user_id = :u, token_jti = :jti, binding_generation = :g, "
                        "bound_at = :now, last_seen_at = :now, capabilities = CAST(:caps AS text[]), "
                        "alert_level = :level WHERE id = :id"
                    ),
                    {
                        "u": user_id,
                        "jti": token_jti,
                        "g": generation,
                        "now": now,
                        "id": existing.id,
                        "caps": list(capabilities),
                        "level": level,
                    },
                )
                return {
                    "id": existing.id,
                    "binding_generation": generation,
                    "rebound": True,
                    "alert_level": level,
                }
            device_id = str(uuid.uuid4())
            conn.execute(
                sa.text(
                    "INSERT INTO push_devices (id, user_id, token_jti, platform, topic, environment, device_token, "
                    "binding_generation, created_at, bound_at, last_seen_at, capabilities, alert_level) "
                    "VALUES (:id, :u, :jti, 'ios', :t, :e, :d, 1, :now, :now, :now, CAST(:caps AS text[]), :level)"
                ),
                {
                    "id": device_id,
                    "u": user_id,
                    "jti": token_jti,
                    "t": topic,
                    "e": environment,
                    "d": device_token,
                    "now": now,
                    "caps": list(capabilities),
                    "level": level,
                },
            )
            return {"id": device_id, "binding_generation": 1, "rebound": False, "alert_level": level}

    def list_for_user(self, user_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT {_COLUMNS} FROM push_devices WHERE user_id = :u AND disabled_at IS NULL "
                    "ORDER BY created_at, id"
                ),
                {"u": user_id},
            ).fetchall()
        return [dict(r._mapping) for r in rows]

    def get(self, device_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(f"SELECT {_COLUMNS}, device_token FROM push_devices WHERE id = :id"), {"id": device_id}
            ).first()
        return None if row is None else dict(row._mapping)

    def delete_for_user(
        self,
        user_id: str,
        device_id: str,
        *,
        token_jti: str | None = None,
        registration_generation: int | None = None,
    ) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "DELETE FROM push_devices WHERE id = :id AND user_id = :u "
                    "AND (token_jti = CAST(:jti AS text) OR binding_generation = CAST(:g AS integer))"
                ),
                {"id": device_id, "u": user_id, "jti": token_jti, "g": registration_generation},
            )
        return result.rowcount == 1

    def disable_for_token(self, token_jti: str, reason: str) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE push_devices SET disabled_at = :now, disabled_reason = :r "
                    "WHERE token_jti = :jti AND disabled_at IS NULL"
                ),
                {"now": datetime.now(UTC), "r": reason, "jti": token_jti},
            )
        return int(result.rowcount or 0)

    def disable_binding(
        self,
        device_id: str,
        binding_generation: int,
        reason: str,
        *,
        invalid_since: datetime | None = None,
    ) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE push_devices SET disabled_at = :now, disabled_reason = :r "
                    "WHERE id = :id AND binding_generation = :g AND disabled_at IS NULL "
                    "AND (CAST(:since AS timestamptz) IS NULL OR bound_at <= CAST(:since AS timestamptz))"
                ),
                {
                    "now": datetime.now(UTC),
                    "r": reason,
                    "id": device_id,
                    "g": binding_generation,
                    "since": invalid_since,
                },
            )
        return result.rowcount == 1

    def active_for_user(self, user_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT id, user_id, token_jti, topic, environment, binding_generation FROM push_devices "
                    "WHERE user_id = :u AND disabled_at IS NULL ORDER BY created_at, id"
                ),
                {"u": user_id},
            ).fetchall()
        return [dict(r._mapping) for r in rows]

    def inbox_targets_on(self, conn: Connection, user_ids: Sequence[str]) -> list[dict[str, Any]]:
        rows = conn.execute(
            sa.text(
                "SELECT id, user_id, environment, binding_generation, alert_level FROM push_devices "
                "WHERE user_id = ANY(CAST(:users AS text[])) AND disabled_at IS NULL "
                "AND :cap = ANY(capabilities) ORDER BY created_at, id FOR KEY SHARE"
            ),
            {"users": list(user_ids), "cap": CAPABILITY_STRUCTURED},
        ).fetchall()
        return [dict(r._mapping) for r in rows]
