from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.agent_instruction_history import audit_revision, record_revision_on
from src.agents_managed import assert_unmanaged
from src.repositories.agent_schedules_pg import delete_on, schedules_lock_key, update_on

_RESTORABLE_AGENT_FIELDS = ("system_prompt", "tone")


def _restored_terms(item: dict[str, Any]) -> tuple[str, ...]:
    return ("schedule", "prompt", "enabled", *(("timezone",) if "timezone" in item else ()))


class AgentSettingsVersionsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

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

    def restore_fields_if_unchanged(self, agent_id: str, written: dict[str, Any], before: dict[str, Any]) -> None:
        assert_unmanaged(agent_id)
        recorded = None
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT system_prompt, tone FROM agents WHERE id = :id FOR UPDATE"), {"id": agent_id}
                )
                .mappings()
                .first()
            )
            if row is None:
                return
            restore = {
                name: before.get(name) or ""
                for name in _RESTORABLE_AGENT_FIELDS
                if name in written and (row[name] or "") == (written[name] or "")
            }
            if not restore:
                return
            assignments = ", ".join(f"{name} = :{name}" for name in restore)
            conn.execute(
                sa.text(f"UPDATE agents SET {assignments}, updated_at = :now WHERE id = :id"),
                {**restore, "now": datetime.now(UTC), "id": agent_id},
            )
            if "system_prompt" in restore:
                recorded = record_revision_on(conn, agent_id, row["system_prompt"], restore["system_prompt"], None)
        audit_revision(recorded)

    def restore_priorities_if_unchanged(self, agent_id: str, written: str, before: str) -> None:
        params = {"a": agent_id, "written": written, "before": before}
        with self._engine.begin() as conn:
            if not written.strip():
                if before.strip():
                    conn.execute(
                        sa.text(
                            "INSERT INTO agent_priorities (agent_id, body, updated_at) "
                            "VALUES (:a, :before, CURRENT_TIMESTAMP) ON CONFLICT (agent_id) DO NOTHING"
                        ),
                        params,
                    )
            elif before.strip():
                conn.execute(
                    sa.text(
                        "UPDATE agent_priorities SET body = :before, updated_at = CURRENT_TIMESTAMP "
                        "WHERE agent_id = :a AND body = :written"
                    ),
                    params,
                )
            else:
                conn.execute(sa.text("DELETE FROM agent_priorities WHERE agent_id = :a AND body = :written"), params)

    def restore_schedule_if_unchanged(
        self, agent_id: str, name: str, written: dict[str, Any] | None, before: dict[str, Any] | None
    ) -> None:
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": schedules_lock_key(agent_id)})
            row = (
                conn.execute(
                    sa.text("SELECT * FROM agent_schedules WHERE agent_id = :a AND name = :n"),
                    {"a": agent_id, "n": name},
                )
                .mappings()
                .first()
            )
            if written is None:
                if row is None and before is not None:
                    conn.execute(
                        sa.text(
                            "INSERT INTO agent_schedules "
                            "(id, agent_id, name, schedule, prompt, enabled, timezone, last_run_at, created_at, "
                            "updated_at) "
                            "VALUES (:id, :a, :n, :schedule, :prompt, :enabled, :timezone, :now, :now, :now) "
                            "ON CONFLICT DO NOTHING"
                        ),
                        {
                            "id": str(uuid4()),
                            "a": agent_id,
                            "n": name,
                            "schedule": before["schedule"],
                            "prompt": before["prompt"],
                            "enabled": bool(before["enabled"]),
                            "timezone": before.get("timezone"),
                            "now": now,
                        },
                    )
                return
            terms = _restored_terms(written)
            if row is None or any(row[key] != written[key] for key in terms):
                return
            if before is None:
                delete_on(conn, row["id"])
            else:
                fields = {key: before[key] for key in terms if key in before}
                moved = any(fields.get(key, row[key]) != row[key] for key in ("schedule", "timezone"))
                update_on(
                    conn,
                    row["id"],
                    {**fields, "enabled": bool(before["enabled"])},
                    reanchor_at=now if moved else None,
                )

    def restore_version_if_unchanged(self, agent_id: str, saved_id: str, kept: dict[str, Any] | None) -> None:
        with self._engine.begin() as conn:
            removed = conn.execute(
                sa.text("DELETE FROM agent_settings_versions WHERE id = :id RETURNING id"), {"id": saved_id}
            ).first()
            if removed is None or kept is None:
                return
            conn.execute(
                sa.text(
                    "INSERT INTO agent_settings_versions "
                    "(id, agent_id, snapshot_json, replaced_by_user_id, reason, created_at) "
                    "VALUES (:id, :a, :snap, :by, :reason, :created_at)"
                ),
                {
                    "id": str(kept["id"]),
                    "a": agent_id,
                    "snap": json.dumps(kept["snapshot"], ensure_ascii=False, default=str),
                    "by": kept.get("replaced_by_user_id"),
                    "reason": str(kept.get("reason") or "update"),
                    "created_at": kept["created_at"],
                },
            )
