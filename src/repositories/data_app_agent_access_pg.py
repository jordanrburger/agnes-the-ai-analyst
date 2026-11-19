from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class DataAppAgentAccessPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def get(self, app_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT app_id, enabled, synced_at, synced_by, manifest_sha "
                        "FROM data_app_agent_access WHERE app_id = :id"
                    ),
                    {"id": app_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def set_enabled(self, app_id: str, enabled: bool, updated_by: str | None) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO data_app_agent_access (app_id, enabled, updated_by, updated_at) "
                    "VALUES (:id, :enabled, :by, now()) "
                    "ON CONFLICT (app_id) DO UPDATE SET enabled = EXCLUDED.enabled, "
                    "updated_by = EXCLUDED.updated_by, updated_at = now()"
                ),
                {"id": app_id, "enabled": enabled, "by": updated_by},
            )

    def mark_synced(self, app_id: str, manifest_sha: str, synced_by: str | None) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO data_app_agent_access "
                    "(app_id, enabled, synced_at, synced_by, manifest_sha, updated_by, updated_at) "
                    "VALUES (:id, false, now(), :by, :sha, :by, now()) "
                    "ON CONFLICT (app_id) DO UPDATE SET synced_at = now(), synced_by = EXCLUDED.synced_by, "
                    "manifest_sha = EXCLUDED.manifest_sha, updated_by = EXCLUDED.updated_by, updated_at = now()"
                ),
                {"id": app_id, "sha": manifest_sha, "by": synced_by},
            )
