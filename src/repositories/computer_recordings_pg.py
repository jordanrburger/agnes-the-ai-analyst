from __future__ import annotations

import json
import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_COLUMNS = (
    "id, computer_id, owner_user_id, status, stop_reason, steps, skill_name, skill_entity_id, "
    "test_status, test_report, started_at, stopped_at, updated_at"
)


def _row(r: Any) -> dict[str, Any]:
    m = dict(r._mapping)
    for key in ("steps", "test_report"):
        if isinstance(m[key], str):
            m[key] = json.loads(m[key])
    for key in ("started_at", "stopped_at", "updated_at"):
        m[key] = m[key].isoformat() if m[key] is not None else None
    return m


class ComputerRecordingsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def create(self, computer_id: str, owner_user_id: str) -> dict[str, Any]:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    f"INSERT INTO computer_recordings (id, computer_id, owner_user_id) "
                    f"VALUES (:id, :computer_id, :owner) RETURNING {_COLUMNS}"
                ),
                {"id": uuid.uuid4().hex, "computer_id": computer_id, "owner": owner_user_id},
            ).one()
        return _row(row)

    def get(self, recording_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(f"SELECT {_COLUMNS} FROM computer_recordings WHERE id = :id"), {"id": recording_id}
            ).fetchone()
        return _row(row) if row is not None else None

    def open_for_computer(self, computer_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    f"SELECT {_COLUMNS} FROM computer_recordings "
                    f"WHERE computer_id = :c AND status = 'recording' ORDER BY started_at DESC LIMIT 1"
                ),
                {"c": computer_id},
            ).fetchone()
        return _row(row) if row is not None else None

    def list_for_computer(self, computer_id: str, limit: int = 50) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT {_COLUMNS} FROM computer_recordings WHERE computer_id = :c "
                    f"ORDER BY started_at DESC LIMIT :n"
                ),
                {"c": computer_id, "n": limit},
            ).fetchall()
        return [_row(r) for r in rows]

    def latest_unsaved(self, computer_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    f"SELECT {_COLUMNS} FROM computer_recordings WHERE computer_id = :c AND status = 'stopped' "
                    "AND jsonb_array_length(steps) > 0 ORDER BY started_at DESC LIMIT 1"
                ),
                {"c": computer_id},
            ).fetchone()
        return _row(row) if row is not None else None

    def mutate_steps(self, recording_id: str, mutate: Any, max_steps: int) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            current = conn.execute(
                sa.text("SELECT steps FROM computer_recordings WHERE id = :id AND status = 'recording' FOR UPDATE"),
                {"id": recording_id},
            ).fetchone()
            if current is None:
                return None
            steps = current[0]
            if isinstance(steps, str):
                steps = json.loads(steps)
            updated = list(mutate(list(steps)))[:max_steps]
            row = conn.execute(
                sa.text(
                    f"UPDATE computer_recordings SET steps = CAST(:steps AS jsonb), updated_at = now() "
                    f"WHERE id = :id RETURNING {_COLUMNS}"
                ),
                {"id": recording_id, "steps": json.dumps(updated)},
            ).one()
        return _row(row)

    def stop(self, recording_id: str, reason: str) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    f"UPDATE computer_recordings SET status = 'stopped', stop_reason = :reason, "
                    f"stopped_at = now(), updated_at = now() WHERE id = :id AND status = 'recording' "
                    f"RETURNING {_COLUMNS}"
                ),
                {"id": recording_id, "reason": reason},
            ).fetchone()
        return _row(row) if row is not None else None

    def set_draft(self, recording_id: str, skill_name: str, entity_id: str) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    f"UPDATE computer_recordings SET status = 'drafted', skill_name = :name, "
                    f"skill_entity_id = :entity, updated_at = now() WHERE id = :id AND status = 'stopped' "
                    f"RETURNING {_COLUMNS}"
                ),
                {"id": recording_id, "name": skill_name, "entity": entity_id},
            ).fetchone()
        return _row(row) if row is not None else None

    def set_test(self, recording_id: str, status: str, report: list[dict[str, Any]]) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    f"UPDATE computer_recordings SET test_status = :status, test_report = CAST(:report AS jsonb), "
                    f"updated_at = now() WHERE id = :id RETURNING {_COLUMNS}"
                ),
                {"id": recording_id, "status": status, "report": json.dumps(report)},
            ).fetchone()
        return _row(row) if row is not None else None
