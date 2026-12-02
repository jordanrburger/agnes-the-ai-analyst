"""Unattended tool approvals per agent — Postgres-only (A3).

No DuckDB sibling by design: ``agent_tool_approvals`` is new app-state, and
the PG-first ratchet says new app-state is Postgres-only. Resolving this repo
on the frozen DuckDB backend raises ``RequiresPostgresBackend``; the routes
turn that into the typed ``501``, and the chat manager's lookup treats it as
"nothing approved" (``app/chat/tool_approvals.py``).

The set is small (one row per approved tool) and is always written whole:
``replace`` is the only mutation, so the API's PUT and the CLI's
add/remove all converge on one statement shape.
"""

from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine


_SELECT_KEYS = sa.text("SELECT grant_key FROM agent_tool_approvals WHERE agent_id = :a ORDER BY grant_key")


class AgentToolApprovalsChanged(Exception):
    pass


class AgentToolApprovalsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def list_keys(self, agent_id: str) -> list[str]:
        """The agent's approved grant keys, sorted."""
        with self._engine.connect() as conn:
            return list(conn.execute(_SELECT_KEYS, {"a": agent_id}).scalars())

    def list_for_agent(self, agent_id: str) -> list[dict[str, Any]]:
        """Rows with who approved each key and when."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT agent_id, grant_key, created_by, created_at FROM agent_tool_approvals "
                    "WHERE agent_id = :a ORDER BY grant_key"
                ),
                {"a": agent_id},
            ).all()
        return [
            {
                "agent_id": r[0],
                "grant_key": r[1],
                "created_by": r[2],
                "created_at": r[3].isoformat() if r[3] else None,
            }
            for r in rows
        ]

    def replace(
        self, agent_id: str, keys: list[str], *, actor_id: str, expected_keys: set[str] | None = None
    ) -> list[str]:
        """Make the agent's approval set exactly ``keys``; returns it sorted.

        One transaction: keys no longer listed are deleted, new ones are
        inserted, and a key that stays keeps its original ``created_by`` /
        ``created_at`` — re-saving the same set is not a new approval.
        """
        wanted = sorted(set(keys))
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT id FROM agents WHERE id = :a FOR NO KEY UPDATE"), {"a": agent_id})
            if expected_keys is not None:
                current = set(conn.execute(_SELECT_KEYS, {"a": agent_id}).scalars())
                if current != expected_keys:
                    raise AgentToolApprovalsChanged
            if wanted:
                conn.execute(
                    sa.text("DELETE FROM agent_tool_approvals WHERE agent_id = :a AND NOT (grant_key = ANY(:keys))"),
                    {"a": agent_id, "keys": wanted},
                )
                conn.execute(
                    sa.text(
                        "INSERT INTO agent_tool_approvals (agent_id, grant_key, created_by) "
                        "SELECT CAST(:a AS VARCHAR), k, CAST(:u AS VARCHAR) FROM unnest(CAST(:keys AS VARCHAR[])) AS k "
                        "ON CONFLICT (agent_id, grant_key) DO NOTHING"
                    ),
                    {"a": agent_id, "u": actor_id, "keys": wanted},
                )
            else:
                conn.execute(sa.text("DELETE FROM agent_tool_approvals WHERE agent_id = :a"), {"a": agent_id})
        return wanted

    def delete_for_agent(self, agent_id: str) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(sa.text("DELETE FROM agent_tool_approvals WHERE agent_id = :a"), {"a": agent_id})
        return int(result.rowcount or 0)
