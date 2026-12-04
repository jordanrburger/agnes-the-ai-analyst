"""Postgres-backed MCPSourceRepository.

Mirrors ``src/repositories/mcp_sources.py``.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.repositories.mcp_sources import KEEP_DISPLAY_NAME, _KeepDisplayName, validate_source_fields


def hold_source(conn: Connection, source_id: str) -> Optional[Dict[str, Any]]:
    row = (
        conn.execute(
            sa.text("SELECT id, transport, url, auth_method FROM mcp_sources WHERE id = :id FOR SHARE"),
            {"id": source_id},
        )
        .mappings()
        .first()
    )
    return dict(row) if row else None


class MCPSourcePgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @staticmethod
    def _decode_row(row: Dict[str, Any]) -> Dict[str, Any]:
        d = dict(row)
        for k in ("args", "env"):
            if d.get(k) is not None and isinstance(d[k], str):
                try:
                    d[k] = json.loads(d[k])
                except (json.JSONDecodeError, TypeError):
                    pass
        return d

    def upsert(
        self,
        *,
        id: str,
        name: str,
        transport: str,
        command: Optional[str] = None,
        args: Optional[List[str]] = None,
        env: Optional[Dict[str, str]] = None,
        url: Optional[str] = None,
        auth_method: Optional[str] = None,
        auth_secret_env: Optional[str] = None,
        enabled: bool = True,
        scope: str = "shared",
        connect_hint: Optional[str] = None,
        display_name: Optional[str] | _KeepDisplayName = KEEP_DISPLAY_NAME,
    ) -> None:
        validate_source_fields(
            transport=transport,
            command=command,
            url=url,
            auth_method=auth_method,
            scope=scope,
        )

        keep_display_name = isinstance(display_name, _KeepDisplayName)
        display_name_update = "mcp_sources.display_name" if keep_display_name else "EXCLUDED.display_name"
        now = datetime.now(timezone.utc)
        args_json = json.dumps(args) if args is not None else None
        env_json = json.dumps(env) if env is not None else None
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    f"""INSERT INTO mcp_sources
                       (id, name, transport, command, args, env, url, auth_method,
                        auth_secret_env, enabled, scope, connect_hint, display_name,
                        created_at, updated_at)
                       VALUES (:id, :name, :transport, :command, :args, :env, :url,
                               :auth_method, :auth_secret_env, :enabled, :scope,
                               :connect_hint, :display_name, :now, :now)
                       ON CONFLICT (id) DO UPDATE SET
                           name            = EXCLUDED.name,
                           transport       = EXCLUDED.transport,
                           command         = EXCLUDED.command,
                           args            = EXCLUDED.args,
                           env             = EXCLUDED.env,
                           url             = EXCLUDED.url,
                           auth_method     = EXCLUDED.auth_method,
                           auth_secret_env = EXCLUDED.auth_secret_env,
                           enabled         = EXCLUDED.enabled,
                           scope           = EXCLUDED.scope,
                           connect_hint    = EXCLUDED.connect_hint,
                           display_name    = {display_name_update},
                           updated_at      = EXCLUDED.updated_at"""
                ),
                {
                    "id": id,
                    "name": name,
                    "transport": transport,
                    "command": command,
                    "args": args_json,
                    "env": env_json,
                    "url": url,
                    "auth_method": auth_method,
                    "auth_secret_env": auth_secret_env,
                    "enabled": enabled,
                    "scope": scope,
                    "connect_hint": connect_hint,
                    "display_name": None if keep_display_name else display_name,
                    "now": now,
                },
            )

    def update(
        self,
        *,
        id: str,
        name: str,
        transport: str,
        command: Optional[str] = None,
        args: Optional[List[str]] = None,
        env: Optional[Dict[str, str]] = None,
        url: Optional[str] = None,
        auth_method: Optional[str] = None,
        auth_secret_env: Optional[str] = None,
        enabled: bool = True,
        scope: str = "shared",
        connect_hint: Optional[str] = None,
        display_name: Optional[str] | _KeepDisplayName = KEEP_DISPLAY_NAME,
        expected_updated_at: Optional[datetime] = None,
        conn: Optional[Connection] = None,
    ) -> bool:
        validate_source_fields(
            transport=transport,
            command=command,
            url=url,
            auth_method=auth_method,
            scope=scope,
        )
        keep_display_name = isinstance(display_name, _KeepDisplayName)
        unchanged = "" if expected_updated_at is None else " AND updated_at = :expected_updated_at"
        statement = sa.text(
            f"""UPDATE mcp_sources SET
                   name            = :name,
                   transport       = :transport,
                   command         = :command,
                   args            = :args,
                   env             = :env,
                   url             = :url,
                   auth_method     = :auth_method,
                   auth_secret_env = :auth_secret_env,
                   enabled         = :enabled,
                   scope           = :scope,
                   connect_hint    = :connect_hint,
                   display_name    = {"display_name" if keep_display_name else ":display_name"},
                   updated_at      = :now
               WHERE id = :id{unchanged}"""
        )
        params: Dict[str, Any] = {
            "id": id,
            "name": name,
            "transport": transport,
            "command": command,
            "args": json.dumps(args) if args is not None else None,
            "env": json.dumps(env) if env is not None else None,
            "url": url,
            "auth_method": auth_method,
            "auth_secret_env": auth_secret_env,
            "enabled": enabled,
            "scope": scope,
            "connect_hint": connect_hint,
            "now": datetime.now(timezone.utc),
        }
        if not keep_display_name:
            params["display_name"] = display_name
        if expected_updated_at is not None:
            params["expected_updated_at"] = expected_updated_at
        if conn is not None:
            return (conn.execute(statement, params).rowcount or 0) > 0
        with self._engine.begin() as own:
            return (own.execute(statement, params).rowcount or 0) > 0

    def get(self, source_id: str) -> Optional[Dict[str, Any]]:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM mcp_sources WHERE id = :id"),
                    {"id": source_id},
                )
                .mappings()
                .first()
            )
        return self._decode_row(dict(row)) if row else None

    def get_by_name(self, name: str) -> Optional[Dict[str, Any]]:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM mcp_sources WHERE name = :name"),
                    {"name": name},
                )
                .mappings()
                .first()
            )
        return self._decode_row(dict(row)) if row else None

    def list_all(self, *, enabled_only: bool = False) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM mcp_sources"
        if enabled_only:
            sql += " WHERE enabled = true"
        sql += " ORDER BY name"
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql)).mappings().all()
        return [self._decode_row(dict(r)) for r in rows]

    def delete(self, source_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("DELETE FROM mcp_sources WHERE id = :id"),
                {"id": source_id},
            )
