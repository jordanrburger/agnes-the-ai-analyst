from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import Any

from src.workflows import definition_view as view
from src.workflows import rights
from src.workflows.validator import iter_steps

AGENT_PREFIX = "agent:"
APPROVE_PREFIX = "approve:"
RUN_PREFIX = "run:"
CONSENT_KIND = "agent_loan"
DISCLOSURE = "The resolved instructions of this agent are copied into runs of this workflow."

_AGENT_APPROVAL = re.compile(r"^agent\(\$bindings\.([a-z][a-z0-9_]*)\)$")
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
            raw = body.get("approval")
            for item in raw if isinstance(raw, list) else [raw]:
                match = _AGENT_APPROVAL.match(item) if isinstance(item, str) else None
                if match is not None:
                    found.setdefault(match.group(1), set()).add(f"{APPROVE_PREFIX}{name}")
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

    def suffix(self, borrower_user_id: str) -> str:
        raw = f"{borrower_user_id}|{self.source_agent_id}|{self.digest}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

    def clone_id(self, borrower_user_id: str) -> str:
        return f"bw-{self.suffix(borrower_user_id)}"

    def clone_slug(self, borrower_user_id: str) -> str:
        return f"borrowed-{self.suffix(borrower_user_id)}"

    def clone_digest(self, borrower_user_id: str) -> str:
        return rights.agent_digest(
            {
                "id": self.clone_id(borrower_user_id),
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


def _profile_fields(raw: dict[str, Any] | None) -> dict[str, Any] | None:
    if not raw:
        return None
    keys = ("sandbox_template", "egress_allow", "max_turns", "tool_timeout_s", "run_budget_usd")
    return {k: raw.get(k) for k in keys}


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
    policy = agent_action_policy_repo().policy_for_agent(str(row["id"]))
    profile = _profile_fields(agent_execution_profiles_repo().get(str(row["id"])))
    provider = str((_load_ai_config_or_none() or {}).get("provider") or "anthropic").lower()
    payload = json.dumps(
        {
            "instructions": text,
            "model": row.get("model"),
            "provider": provider,
            "policy": policy,
            "profile": profile,
        },
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    digest = "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return AgentSpec(
        str(row["id"]), str(row.get("name") or row["slug"]), text, row.get("model"), provider, policy, profile, digest
    )


def materialize(spec: AgentSpec, borrower_user_id: str) -> str:
    from sqlalchemy.exc import IntegrityError

    from src.repositories import agent_action_policy_repo, agent_execution_profiles_repo, agents_repo

    clone_id = spec.clone_id(borrower_user_id)
    repo = agents_repo()
    if repo.get_by_id(clone_id) is None:
        try:
            repo.create(
                id=clone_id,
                owner_user_id=borrower_user_id,
                name=f"{spec.name} (borrowed)",
                slug=spec.clone_slug(borrower_user_id),
                description="A copy of a lent agent, made when the workflow was activated.",
                system_prompt=spec.instructions or None,
                model=spec.model,
                status="ready",
            )
        except IntegrityError:
            pass
        agent_action_policy_repo().replace(clone_id, spec.policy, borrower_user_id)
        if spec.profile:
            agent_execution_profiles_repo().upsert(
                clone_id,
                sandbox_template=spec.profile["sandbox_template"],
                egress_allow=list(spec.profile["egress_allow"] or []),
                max_turns=spec.profile["max_turns"],
                tool_timeout_s=spec.profile["tool_timeout_s"],
                run_budget_usd=spec.profile["run_budget_usd"],
                updated_by=borrower_user_id,
            )
    stored = repo.get_by_id(clone_id)
    if stored is None or rights.agent_digest(stored) != spec.clone_digest(borrower_user_id):
        raise SpecRefused("the borrowed copy of the agent does not match its specification")
    return clone_id


def borrow_problem(consent_id: str, lender_user_id: str, conn: Any = None) -> str | None:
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
            {"id": consent_id},
        ).first()
        if live is None:
            return "the person who lent the agent withdrew the consent or it expired"
        active = connection.execute(sa.text("SELECT active FROM users WHERE id = :u"), {"u": lender_user_id}).scalar()
        if active is not True:
            return "the person who lent the agent is no longer an active account"
        return None

    if conn is not None:
        return check(conn)
    with workflows_repo().engine.connect() as connection:
        return check(connection)
