from __future__ import annotations

import json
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
                        "SELECT app_id, enabled, synced_at, synced_by, manifest_sha, allowed_agent_ids "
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

    def set_allowed_agents(self, app_id: str, agent_ids: list[str] | None, updated_by: str | None) -> None:
        payload = None if agent_ids is None else json.dumps(agent_ids)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO data_app_agent_access (app_id, enabled, allowed_agent_ids, updated_by, updated_at) "
                    "VALUES (:id, false, CAST(:ids AS jsonb), :by, now()) "
                    "ON CONFLICT (app_id) DO UPDATE SET allowed_agent_ids = EXCLUDED.allowed_agent_ids, "
                    "updated_by = EXCLUDED.updated_by, updated_at = now()"
                ),
                {"id": app_id, "ids": payload, "by": updated_by},
            )

    def set_access(
        self,
        app_id: str,
        *,
        enabled: bool | None,
        agent_ids: list[str] | None,
        set_agents: bool,
        updated_by: str | None,
    ) -> None:
        payload = None if agent_ids is None else json.dumps(agent_ids)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO data_app_agent_access (app_id, enabled, allowed_agent_ids, updated_by, updated_at) "
                    "VALUES (:id, COALESCE(CAST(:enabled AS boolean), false), "
                    "CASE WHEN :set_agents THEN CAST(:ids AS jsonb) END, :by, now()) "
                    "ON CONFLICT (app_id) DO UPDATE SET "
                    "enabled = COALESCE(CAST(:enabled AS boolean), data_app_agent_access.enabled), "
                    "allowed_agent_ids = CASE WHEN :set_agents THEN EXCLUDED.allowed_agent_ids "
                    "ELSE data_app_agent_access.allowed_agent_ids END, "
                    "updated_by = EXCLUDED.updated_by, updated_at = now()"
                ),
                {"id": app_id, "enabled": enabled, "ids": payload, "set_agents": set_agents, "by": updated_by},
            )
