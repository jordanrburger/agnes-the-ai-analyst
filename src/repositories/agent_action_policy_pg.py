from __future__ import annotations

from src.agents_managed import assert_unmanaged

import json
from collections.abc import Iterable, Mapping
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class AgentActionPolicyPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def policy_for_agent(self, agent_id: str) -> dict[str, dict[str, Any]]:
        return self.policies_for_agents([agent_id]).get(agent_id, {})

    def policies_for_agents(self, agent_ids: Iterable[str]) -> dict[str, dict[str, dict[str, Any]]]:
        ids = list(agent_ids)
        if not ids:
            return {}
        out: dict[str, dict[str, dict[str, Any]]] = {}
        with self._engine.connect() as conn:
            for agent_id, tool_id, constraints in conn.execute(
                sa.text(
                    "SELECT agent_id, tool_id, arg_constraints FROM agent_action_tools "
                    "WHERE agent_id = ANY(:ids) ORDER BY agent_id, tool_id"
                ),
                {"ids": ids},
            ):
                out.setdefault(agent_id, {})[tool_id] = constraints if isinstance(constraints, dict) else {}
        return out

    def delete_for_agent(self, agent_id: str) -> None:
        assert_unmanaged(agent_id)
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM agent_action_tools WHERE agent_id = :a"), {"a": agent_id})

    def replace(self, agent_id: str, policy: Mapping[str, Mapping[str, Any]], set_by: str) -> None:
        assert_unmanaged(agent_id)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("DELETE FROM agent_action_tools WHERE agent_id = :a AND NOT (tool_id = ANY(:keep))"),
                {"a": agent_id, "keep": sorted(policy)},
            )
            for tool_id, constraints in sorted(policy.items()):
                conn.execute(
                    sa.text(
                        "INSERT INTO agent_action_tools (agent_id, tool_id, arg_constraints, set_by) "
                        "VALUES (:a, :t, CAST(:c AS jsonb), :by) "
                        "ON CONFLICT (agent_id, tool_id) DO UPDATE SET arg_constraints = EXCLUDED.arg_constraints, "
                        "set_by = EXCLUDED.set_by, set_at = CURRENT_TIMESTAMP "
                        "WHERE agent_action_tools.arg_constraints <> EXCLUDED.arg_constraints"
                    ),
                    {"a": agent_id, "t": tool_id, "c": json.dumps(constraints, sort_keys=True), "by": set_by},
                )
