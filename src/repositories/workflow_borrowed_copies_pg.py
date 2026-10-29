from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.agent_instruction_history import record_revision_on
from src.repositories.agent_execution_profiles_pg import egress_hosts

PROFILE_COLUMNS = ("sandbox_template", "egress_allow", "max_turns", "tool_timeout_s", "run_budget_usd")


class WorkflowBorrowedCopiesPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def exists(self, conn: Any, agent_id: str) -> bool:
        return conn.execute(sa.text("SELECT 1 FROM agents WHERE id = :id"), {"id": agent_id}).first() is not None

    def create_copy(
        self,
        conn: Any,
        *,
        agent_id: str,
        owner_user_id: str,
        name: str,
        slug: str,
        description: str,
        system_prompt: str | None,
        model: str | None,
        policy: dict[str, Any],
        profile: dict[str, Any] | None,
    ) -> tuple[bool, dict[str, Any] | None]:
        inserted = conn.execute(
            sa.text(
                "INSERT INTO agents (id, owner_user_id, name, slug, description, system_prompt, model, "
                "plugins_mode, connections_mode, tables_mode, memory_mode, memory_write_mode, is_default, "
                "graph_mode, runtime, role, tone, greeting, knowledge, plugins, surfaces, status, "
                "created_at, updated_at) VALUES (:id, :owner, :name, :slug, :description, :prompt, :model, "
                "'all', 'all', 'all', 'all', 'propose', FALSE, 'all', 'sandbox', '', 'concise', '', '[]', "
                "'[]', '{}', 'ready', :now, :now) ON CONFLICT DO NOTHING"
            ),
            {
                "id": agent_id,
                "owner": owner_user_id,
                "name": name,
                "slug": slug,
                "description": description,
                "prompt": system_prompt,
                "model": model,
                "now": datetime.now(UTC),
            },
        )
        if not inserted.rowcount:
            return False, None
        revision = record_revision_on(conn, agent_id, None, system_prompt, None)
        for tool_id, constraints in sorted(policy.items()):
            conn.execute(
                sa.text(
                    "INSERT INTO agent_action_tools (agent_id, tool_id, arg_constraints, set_by) "
                    "VALUES (:a, :t, CAST(:c AS jsonb), :by) ON CONFLICT (agent_id, tool_id) DO UPDATE "
                    "SET arg_constraints = EXCLUDED.arg_constraints, set_by = EXCLUDED.set_by"
                ),
                {"a": agent_id, "t": tool_id, "c": json.dumps(constraints, sort_keys=True), "by": owner_user_id},
            )
        if profile:
            conn.execute(
                sa.text(
                    "INSERT INTO agent_execution_profiles (agent_id, sandbox_template, egress_allow, "
                    "max_turns, tool_timeout_s, run_budget_usd, updated_by, updated_at) VALUES "
                    "(:a, :t, :e, :m, :to, :b, :u, CURRENT_TIMESTAMP) ON CONFLICT (agent_id) DO UPDATE SET "
                    "sandbox_template = EXCLUDED.sandbox_template, egress_allow = EXCLUDED.egress_allow, "
                    "max_turns = EXCLUDED.max_turns, tool_timeout_s = EXCLUDED.tool_timeout_s, "
                    "run_budget_usd = EXCLUDED.run_budget_usd, updated_by = EXCLUDED.updated_by, "
                    "updated_at = CURRENT_TIMESTAMP"
                ),
                {
                    "a": agent_id,
                    "t": profile["sandbox_template"],
                    "e": json.dumps(list(profile["egress_allow"])),
                    "m": profile["max_turns"],
                    "to": profile["tool_timeout_s"],
                    "b": profile["run_budget_usd"],
                    "u": owner_user_id,
                },
            )
        return True, revision

    def read_copy(self, conn: Any, agent_id: str) -> dict[str, Any] | None:
        row = (
            conn.execute(
                sa.text("SELECT system_prompt, model, status, deleted_at, owner_user_id FROM agents WHERE id = :a"),
                {"a": agent_id},
            )
            .mappings()
            .first()
        )
        if row is None:
            return None
        paused = conn.execute(sa.text("SELECT 1 FROM agent_pauses WHERE agent_id = :a"), {"a": agent_id}).first()
        policy = {
            tool: (constraints if isinstance(constraints, dict) else {})
            for tool, constraints in conn.execute(
                sa.text("SELECT tool_id, arg_constraints FROM agent_action_tools WHERE agent_id = :a"),
                {"a": agent_id},
            )
        }
        profile_row = conn.execute(
            sa.text(f"SELECT {', '.join(PROFILE_COLUMNS)} FROM agent_execution_profiles WHERE agent_id = :a"),
            {"a": agent_id},
        ).first()
        profile = dict(zip(PROFILE_COLUMNS, profile_row, strict=True)) if profile_row is not None else None
        if profile is not None:
            profile["egress_allow"] = egress_hosts(profile["egress_allow"])
        return {
            **dict(row),
            "paused": paused is not None,
            "policy": policy,
            "profile": profile,
        }
