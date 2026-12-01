from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine


def append_agent_held_on(conn: Any, app_id: str, agent_id: str) -> bool:
    held = conn.execute(
        sa.text(
            "SELECT 1 FROM data_app_agent_access WHERE app_id = :id "
            "AND COALESCE(append_agent_ids, '[]'::jsonb) @> jsonb_build_array(CAST(:agent AS text)) FOR SHARE"
        ),
        {"id": app_id, "agent": agent_id},
    ).first()
    return held is not None


def add_append_agent_on(conn: Any, app_id: str, agent_id: str, updated_by: str | None) -> bool:
    added = conn.execute(
        sa.text(
            "INSERT INTO data_app_agent_access AS t (app_id, enabled, append_agent_ids, updated_by, updated_at) "
            "VALUES (:id, false, jsonb_build_array(CAST(:agent AS text)), :by, now()) "
            "ON CONFLICT (app_id) DO UPDATE SET "
            "append_agent_ids = COALESCE(t.append_agent_ids, '[]'::jsonb) || jsonb_build_array(CAST(:agent AS text)), "
            "updated_by = EXCLUDED.updated_by, updated_at = now() "
            "WHERE NOT (COALESCE(t.append_agent_ids, '[]'::jsonb) @> jsonb_build_array(CAST(:agent AS text))) "
            "RETURNING app_id"
        ),
        {"id": app_id, "agent": agent_id, "by": updated_by},
    ).first()
    return added is not None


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
                        "SELECT app_id, enabled, synced_at, synced_by, manifest_sha, allowed_agent_ids, append_agent_ids "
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
        append_agent_ids: list[str] | None = None,
        set_append: bool = False,
        append_add: list[str] | None = None,
        append_remove: list[str] | None = None,
        append_keep: list[str] | None = None,
    ) -> dict[str, Any]:
        payload = None if agent_ids is None else json.dumps(agent_ids)
        append_payload = None if append_agent_ids is None else json.dumps(append_agent_ids)
        delta = append_add is not None or append_remove is not None
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "INSERT INTO data_app_agent_access AS t "
                        "(app_id, enabled, allowed_agent_ids, append_agent_ids, updated_by, updated_at) "
                        "VALUES (:id, COALESCE(CAST(:enabled AS boolean), false), "
                        "CASE WHEN :set_agents THEN CAST(:ids AS jsonb) END, "
                        "CASE WHEN :set_append THEN (SELECT COALESCE(jsonb_agg(x.v ORDER BY x.o), '[]'::jsonb) "
                        "FROM jsonb_array_elements_text(CAST(:append_ids AS jsonb)) WITH ORDINALITY AS x(v, o) "
                        "WHERE x.v <> ALL (CAST(:keep AS text[]))) "
                        "WHEN :delta THEN CAST(:add AS jsonb) END, :by, now()) "
                        "ON CONFLICT (app_id) DO UPDATE SET "
                        "enabled = COALESCE(CAST(:enabled AS boolean), t.enabled), "
                        "allowed_agent_ids = CASE WHEN :set_agents THEN EXCLUDED.allowed_agent_ids "
                        "ELSE t.allowed_agent_ids END, "
                        "append_agent_ids = CASE WHEN :set_append THEN (SELECT COALESCE(jsonb_agg(x.v ORDER BY x.o), "
                        "'[]'::jsonb) FROM jsonb_array_elements_text(CAST(:append_ids AS jsonb)) "
                        "WITH ORDINALITY AS x(v, o) WHERE x.v <> ALL (CAST(:keep AS text[])) "
                        "OR COALESCE(t.append_agent_ids, '[]'::jsonb) @> to_jsonb(x.v)) "
                        "WHEN :delta THEN (SELECT COALESCE(jsonb_agg(e.v ORDER BY e.o), '[]'::jsonb) FROM ("
                        "SELECT DISTINCT ON (x.v) x.v, x.o FROM jsonb_array_elements_text("
                        "COALESCE(t.append_agent_ids, '[]'::jsonb) || CAST(:add AS jsonb)) "
                        "WITH ORDINALITY AS x(v, o) ORDER BY x.v, x.o) e "
                        "WHERE e.v <> ALL (CAST(:remove AS text[]))) "
                        "ELSE t.append_agent_ids END, "
                        "updated_by = EXCLUDED.updated_by, updated_at = now() "
                        "RETURNING app_id, enabled, synced_at, synced_by, manifest_sha, allowed_agent_ids, "
                        "append_agent_ids"
                    ),
                    {
                        "id": app_id,
                        "enabled": enabled,
                        "ids": payload,
                        "set_agents": set_agents,
                        "append_ids": append_payload,
                        "set_append": set_append,
                        "delta": delta,
                        "add": json.dumps(list(append_add or [])),
                        "remove": list(append_remove or []),
                        "keep": list(append_keep or []),
                        "by": updated_by,
                    },
                )
                .mappings()
                .one()
            )
        return dict(row)
