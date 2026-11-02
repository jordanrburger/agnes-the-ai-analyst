"""Per-agent execution profiles — Postgres-only (A3).

§E of ``docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md``.
No DuckDB sibling by design: ``agent_execution_profiles`` is new app-state,
and the PG-first ratchet makes new app-state Postgres-only. Resolving this
repo on the frozen DuckDB backend raises ``RequiresPostgresBackend``; the
routes turn that into the typed ``501`` and every enforcement point
(``app.agent_execution_policy.load_effective_profile``) into "no profile".

Validation against the operator's policy is the caller's job
(``app.agent_execution_policy.validate_profile``) — this layer stores what it
is given. Reach it only through ``src.repositories.agent_execution_profiles_repo()``.
"""

from __future__ import annotations

from src.agents_managed import assert_unmanaged

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

_SELECT = (
    "SELECT agent_id, sandbox_template, egress_allow, max_turns, tool_timeout_s, "
    "run_budget_usd, max_run_minutes, updated_by, updated_at FROM agent_execution_profiles"
)


def egress_hosts(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [h for h in raw if isinstance(h, str)]
    if isinstance(raw, str):
        try:
            value = json.loads(raw)
        except (ValueError, TypeError):
            return []
        return [h for h in value if isinstance(h, str)] if isinstance(value, list) else []
    return []


def _row(r: Any) -> dict[str, Any]:
    m = r._mapping
    budget = m["run_budget_usd"]
    return {
        "agent_id": m["agent_id"],
        "sandbox_template": m["sandbox_template"],
        "egress_allow": egress_hosts(m["egress_allow"]),
        "max_turns": m["max_turns"],
        "tool_timeout_s": m["tool_timeout_s"],
        "run_budget_usd": float(budget) if budget is not None else None,
        "max_run_minutes": m["max_run_minutes"],
        "updated_by": m["updated_by"],
        "updated_at": m["updated_at"].isoformat() if m["updated_at"] else None,
    }


class AgentExecutionProfilesPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self, agent_id: str) -> dict[str, Any] | None:
        """One primary-key read — this runs per brokered completion for an
        agent-bound session, so it must stay a single indexed lookup."""
        with self._engine.connect() as conn:
            r = conn.execute(sa.text(f"{_SELECT} WHERE agent_id = :a"), {"a": agent_id}).first()
        return _row(r) if r is not None else None

    def upsert(
        self,
        agent_id: str,
        *,
        sandbox_template: str | None,
        egress_allow: list[str],
        max_turns: int | None,
        tool_timeout_s: int | None,
        run_budget_usd: float | None,
        updated_by: str | None,
        max_run_minutes: int | None = None,
    ) -> dict[str, Any]:
        assert_unmanaged(agent_id)
        """Replace the agent's profile (PUT semantics — every field is written)."""
        params = {
            "a": agent_id,
            "t": sandbox_template,
            "e": json.dumps(list(egress_allow or [])),
            "m": max_turns,
            "to": tool_timeout_s,
            "b": run_budget_usd,
            "r": max_run_minutes,
            "u": updated_by,
        }
        with self._engine.begin() as conn:
            r = conn.execute(
                sa.text(
                    "INSERT INTO agent_execution_profiles "
                    "(agent_id, sandbox_template, egress_allow, max_turns, tool_timeout_s, "
                    " run_budget_usd, max_run_minutes, updated_by, updated_at) "
                    "VALUES (:a, :t, :e, :m, :to, :b, :r, :u, CURRENT_TIMESTAMP) "
                    "ON CONFLICT (agent_id) DO UPDATE SET "
                    "  sandbox_template = EXCLUDED.sandbox_template, "
                    "  egress_allow = EXCLUDED.egress_allow, "
                    "  max_turns = EXCLUDED.max_turns, "
                    "  tool_timeout_s = EXCLUDED.tool_timeout_s, "
                    "  run_budget_usd = EXCLUDED.run_budget_usd, "
                    "  max_run_minutes = EXCLUDED.max_run_minutes, "
                    "  updated_by = EXCLUDED.updated_by, "
                    "  updated_at = CURRENT_TIMESTAMP "
                    "RETURNING agent_id, sandbox_template, egress_allow, max_turns, tool_timeout_s, "
                    "  run_budget_usd, max_run_minutes, updated_by, updated_at"
                ),
                params,
            ).first()
        return _row(r)

    def delete(self, agent_id: str) -> bool:
        assert_unmanaged(agent_id)
        with self._engine.begin() as conn:
            r = conn.execute(
                sa.text("DELETE FROM agent_execution_profiles WHERE agent_id = :a RETURNING 1"), {"a": agent_id}
            ).first()
        return r is not None

    def delete_for_agent(self, agent_id: str) -> None:
        assert_unmanaged(agent_id)
        """Agent-delete cascade (agents are soft-deleted, so the FK's
        ``ON DELETE CASCADE`` never fires on the normal path)."""
        self.delete(agent_id)
