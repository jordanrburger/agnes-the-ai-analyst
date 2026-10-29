from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from typing import Any

from src.agents_managed import MANAGED_PREFIX, MANAGED_SLUG_PREFIX
from src.workflows import definition_view as view
from src.workflows import rights
from src.workflows.approval_policy import parse_policy
from src.workflows.validator import iter_steps

AGENT_PREFIX = "agent:"
APPROVE_PREFIX = "approve:"
RUN_PREFIX = "run:"
CONSENT_KIND = "agent_loan"
DISCLOSURE = "The resolved instructions of this agent are copied into runs of this workflow."

_AGENT_REF = re.compile(r"^\$bindings\.([a-z][a-z0-9_]*)$")


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("workflow_shared_agents"))


def is_agent_connection(connection: str) -> bool:
    return str(connection).strip().casefold().startswith(AGENT_PREFIX)


def agent_connection(slug: str) -> str:
    return f"{AGENT_PREFIX}{slug}"


def slug_of(connection: str) -> str:
    return str(connection).strip()[len(AGENT_PREFIX) :]


def covers(patterns: Any, operation: str) -> bool:
    return any(fnmatchcase(operation, str(p)) for p in patterns or [])


@dataclass(frozen=True)
class LentRequirement:
    binding: str
    slug: str
    person_label: str
    person_user_id: str | None
    operations: tuple[str, ...]


def binding_owner(definition: dict[str, Any], binding: str) -> tuple[str, str | None] | None:
    found = view.binding_entry(definition, f"$bindings.{binding}")
    if found is None or found[0] != "agent":
        return None
    owner_ref = found[2].get("owner")
    if not owner_ref:
        return None
    person = view.binding_entry(definition, owner_ref)
    if person is None:
        return str(owner_ref), None
    user = rights.user_by_email(str(person[1]))
    return str(person[1]), (str(user["id"]) if user else None)


def agent_uses(definition: dict[str, Any]) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for name, body in iter_steps(definition.get("do") or []):
        if not isinstance(body, dict):
            continue
        if body.get("call") or body.get("action"):
            for stage in parse_policy(body.get("approval")):
                if stage.mode == "agent" and stage.binding:
                    found.setdefault(stage.binding, set()).add(f"{APPROVE_PREFIX}{name}")
        ref = body.get("agent")
        match = _AGENT_REF.match(ref) if isinstance(ref, str) else None
        if match is not None:
            found.setdefault(match.group(1), set()).add(f"{RUN_PREFIX}{name}")
    return found


def lent_requirements(definition: dict[str, Any], owner_user_id: str | None) -> list[LentRequirement]:
    out: list[LentRequirement] = []
    for binding, operations in sorted(agent_uses(definition).items()):
        who = binding_owner(definition, binding)
        entry = view.binding_entry(definition, f"$bindings.{binding}")
        if who is None or entry is None or who[1] == owner_user_id:
            continue
        out.append(LentRequirement(binding, str(entry[1]), who[0], who[1], tuple(sorted(operations))))
    return out


class SpecRefused(Exception):
    pass


def _num(value: Any) -> float | None:
    return None if value is None else float(value)


def _profile_fields(raw: dict[str, Any] | None) -> dict[str, Any] | None:
    if not raw:
        return None
    return {
        "sandbox_template": raw.get("sandbox_template"),
        "egress_allow": list(raw.get("egress_allow") or []),
        "max_turns": raw.get("max_turns"),
        "tool_timeout_s": raw.get("tool_timeout_s"),
        "run_budget_usd": _num(raw.get("run_budget_usd")),
    }


def copy_digest(
    instructions: str | None, model: str | None, policy: dict[str, Any], profile: dict[str, Any] | None
) -> str:
    payload = json.dumps(
        {"instructions": instructions, "model": model, "policy": policy, "profile": profile},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class AgentSpec:
    source_agent_id: str
    name: str
    instructions: str
    model: str | None
    provider: str
    policy: dict[str, dict[str, Any]]
    profile: dict[str, Any] | None
    digest: str

    def base_id(self, borrower_user_id: str, artifact_id: str) -> str:
        raw = f"{borrower_user_id}|{artifact_id}|{self.source_agent_id}|{self.digest}"
        return MANAGED_PREFIX + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

    def copy_digest(self) -> str:
        return copy_digest(self.instructions or None, self.model, self.policy, self.profile)

    def agent_digest(self, clone_id: str) -> str:
        return rights.agent_digest(
            {
                "id": clone_id,
                "system_prompt": self.instructions or None,
                "model": self.model,
                "role": "",
                "tone": "concise",
                "greeting": "",
                "knowledge": "[]",
                "plugins": "[]",
                "plugins_mode": "all",
                "connections_mode": "all",
            }
        )


def slug_for(clone_id: str) -> str:
    return MANAGED_SLUG_PREFIX + clone_id[len(MANAGED_PREFIX) :]


def build_spec(agent: dict[str, Any], lender_user_id: str) -> AgentSpec:
    from app.artifacts.access import at_least, effective_level
    from connectors.llm.factory import _load_ai_config_or_none
    from src.repositories import agent_action_policy_repo, agent_execution_profiles_repo
    from src.voice import instructions as ins

    row = dict(agent)
    artifact_id = ins.bound_artifact_id(row)
    if artifact_id is not None:
        artifact = ins._load_artifact(artifact_id) if artifact_id else None
        lender = ins._with_admin_flag({"id": lender_user_id})
        if artifact is None or not at_least(effective_level(lender, artifact), "manage"):
            raise SpecRefused("the lender may read the agent's instruction artifact but not hand it out")
    try:
        text = ins.resolve_agent_instructions(row).text.strip()
    except ins.InstructionsUnavailable as exc:
        raise SpecRefused(f"the agent's instructions are unavailable ({exc.code})") from exc
    policy = {k: dict(v) for k, v in agent_action_policy_repo().policy_for_agent(str(row["id"])).items()}
    profile = _profile_fields(agent_execution_profiles_repo().get(str(row["id"])))
    provider = str((_load_ai_config_or_none() or {}).get("provider") or "anthropic").lower()
    payload = json.dumps(
        {"instructions": text, "model": row.get("model"), "provider": provider, "policy": policy, "profile": profile},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    digest = "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return AgentSpec(
        str(row["id"]), str(row.get("name") or row["slug"]), text, row.get("model"), provider, policy, profile, digest
    )


def pick_copy_id(spec: AgentSpec, borrower_user_id: str, artifact_id: str) -> str:
    from src.repositories import agents_repo

    base = spec.base_id(borrower_user_id, artifact_id)
    for generation in range(10):
        candidate = base if generation == 0 else f"{base}-{generation}"
        row = agents_repo().get_by_id(candidate, include_managed=True)
        if row is None:
            return candidate
        if row.get("deleted_at") is None and row["owner_user_id"] == borrower_user_id:
            return candidate
    raise SpecRefused("too many deleted copies of this agent exist")


def materialize(spec: AgentSpec, borrower_user_id: str, clone_id: str, conn: Any) -> dict[str, Any] | None:
    import sqlalchemy as sa

    from src.agent_instruction_history import record_revision_on

    revision = None
    exists = conn.execute(sa.text("SELECT 1 FROM agents WHERE id = :id"), {"id": clone_id}).first()
    if exists is None:
        now = datetime.now(UTC)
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
                "id": clone_id,
                "owner": borrower_user_id,
                "name": f"{spec.name} (borrowed)",
                "slug": slug_for(clone_id),
                "description": "A copy of a lent agent, made when the workflow was activated.",
                "prompt": spec.instructions or None,
                "model": spec.model,
                "now": now,
            },
        )
        if inserted.rowcount:
            revision = record_revision_on(conn, clone_id, None, spec.instructions or None, None)
            for tool_id, constraints in sorted(spec.policy.items()):
                conn.execute(
                    sa.text(
                        "INSERT INTO agent_action_tools (agent_id, tool_id, arg_constraints, set_by) "
                        "VALUES (:a, :t, CAST(:c AS jsonb), :by) ON CONFLICT (agent_id, tool_id) DO UPDATE "
                        "SET arg_constraints = EXCLUDED.arg_constraints, set_by = EXCLUDED.set_by"
                    ),
                    {"a": clone_id, "t": tool_id, "c": json.dumps(constraints, sort_keys=True), "by": borrower_user_id},
                )
            if spec.profile:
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
                        "a": clone_id,
                        "t": spec.profile["sandbox_template"],
                        "e": json.dumps(list(spec.profile["egress_allow"])),
                        "m": spec.profile["max_turns"],
                        "to": spec.profile["tool_timeout_s"],
                        "b": spec.profile["run_budget_usd"],
                        "u": borrower_user_id,
                    },
                )
    problem = copy_problem(conn, clone_id, spec.copy_digest(), borrower_user_id)
    if problem:
        raise SpecRefused(problem)
    return revision


_PROFILE_COLUMNS = ("sandbox_template", "egress_allow", "max_turns", "tool_timeout_s", "run_budget_usd")


def copy_problem(conn: Any, agent_id: str, expected_digest: str, borrower_user_id: str) -> str | None:
    import sqlalchemy as sa

    row = (
        conn.execute(
            sa.text("SELECT system_prompt, model, status, deleted_at, owner_user_id FROM agents WHERE id = :a"),
            {"a": agent_id},
        )
        .mappings()
        .first()
    )
    if row is None or row["deleted_at"] is not None or row["owner_user_id"] != borrower_user_id:
        return "the borrowed copy of the agent is gone; activate the workflow again"
    if str(row["status"] or "draft") != "ready":
        return "the borrowed copy of the agent is not ready"
    if conn.execute(sa.text("SELECT 1 FROM agent_pauses WHERE agent_id = :a"), {"a": agent_id}).first():
        return "the borrowed copy of the agent is paused"
    policy = {
        tool: (constraints if isinstance(constraints, dict) else {})
        for tool, constraints in conn.execute(
            sa.text("SELECT tool_id, arg_constraints FROM agent_action_tools WHERE agent_id = :a"), {"a": agent_id}
        )
    }
    profile_row = conn.execute(
        sa.text(f"SELECT {', '.join(_PROFILE_COLUMNS)} FROM agent_execution_profiles WHERE agent_id = :a"),
        {"a": agent_id},
    ).first()
    profile = (
        _profile_fields(dict(zip(_PROFILE_COLUMNS, profile_row, strict=True))) if profile_row is not None else None
    )
    if copy_digest(row["system_prompt"] or None, row["model"], policy, profile) != expected_digest:
        return "the borrowed copy of the agent was changed after the workflow was activated; activate it again"
    return None


def borrow_problem(borrowed: Any, conn: Any = None) -> str | None:
    import sqlalchemy as sa

    from src.repositories import workflows_repo

    if not enabled():
        return "using another person's agent in a workflow is switched off"

    def check(connection: Any) -> str | None:
        live = connection.execute(
            sa.text(
                "SELECT 1 FROM workflow_consents WHERE id = :id AND revoked_at IS NULL "
                "AND (expires_at IS NULL OR expires_at > clock_timestamp())"
            ),
            {"id": borrowed["consent_id"]},
        ).first()
        if live is None:
            return "the person who lent the agent withdrew the consent or it expired"
        active = connection.execute(
            sa.text("SELECT active FROM users WHERE id = :u"), {"u": borrowed["lender_user_id"]}
        ).scalar()
        if active is not True:
            return "the person who lent the agent is no longer an active account"
        return copy_problem(connection, borrowed["agent_id"], borrowed["copy_digest"], borrowed["borrower_user_id"])

    if conn is not None:
        return check(conn)
    with workflows_repo().engine.connect() as connection:
        return check(connection)
