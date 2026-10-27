from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from typing import Any

from src.workflows import definition_view as view
from src.workflows import rights
from src.workflows.validator import iter_steps

AGENT_PREFIX = "agent:"
APPROVE_PREFIX = "approve:"
CONSENT_KIND = "approver_agent"

_AGENT_APPROVAL = re.compile(r"^agent\(\$bindings\.([a-z][a-z0-9_]*)\)$")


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


def shared_agent_problem(user_id: str, agent: dict[str, Any]) -> str | None:
    if not enabled():
        return "using another person's agent in a workflow is switched off"
    if not rights.agent_shared_with(user_id, str(agent["id"])):
        return "the agent is not shared with the workflow's owner"
    return None


@dataclass(frozen=True)
class LentRequirement:
    binding: str
    slug: str
    person_label: str
    person_user_id: str | None
    steps: tuple[str, ...]

    @property
    def operations(self) -> tuple[str, ...]:
        return tuple(f"{APPROVE_PREFIX}{step}" for step in self.steps)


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


def approver_steps(definition: dict[str, Any]) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for name, body in iter_steps(definition.get("do") or []):
        if not isinstance(body, dict) or not (body.get("call") or body.get("action")):
            continue
        raw = body.get("approval")
        for item in raw if isinstance(raw, list) else [raw]:
            match = _AGENT_APPROVAL.match(item) if isinstance(item, str) else None
            if match is not None and name not in found.setdefault(match.group(1), []):
                found[match.group(1)].append(name)
    return found


def lent_requirements(definition: dict[str, Any], owner_user_id: str | None) -> list[LentRequirement]:
    out: list[LentRequirement] = []
    for binding, steps in sorted(approver_steps(definition).items()):
        who = binding_owner(definition, binding)
        entry = view.binding_entry(definition, f"$bindings.{binding}")
        if who is None or entry is None or who[1] == owner_user_id:
            continue
        out.append(LentRequirement(binding, str(entry[1]), who[0], who[1], tuple(sorted(steps))))
    return out


def consent_problem(row: dict[str, Any], agent: dict[str, Any], req: LentRequirement) -> str | None:
    scope = row.get("scope") or {}
    if scope.get("kind") != CONSENT_KIND:
        return "approver_consent_missing"
    if not all(covers(scope.get("operations"), op) for op in req.operations):
        return "approver_consent_missing"
    if scope.get("agent_id") != agent["id"] or scope.get("agent_digest") != rights.approver_digest(agent):
        return "approver_agent_changed"
    return None


def lent_agent_problem(*, artifact_id: str, activation_id: str, agent_id: str, step_name: str) -> str | None:
    from src.repositories import agents_repo, workflow_activations_repo, workflow_authority_repo

    if not enabled():
        return "using another person's agent in a workflow is switched off"
    activation = workflow_activations_repo().get(activation_id)
    pins = ((activation or {}).get("pins") or {}).get("approver_agents") or {}
    pin = next((p for p in pins.values() if p.get("agent_id") == agent_id), None)
    if pin is None:
        return "this agent was not lent to the workflow by its activation"
    agent = agents_repo().get_by_id(agent_id)
    if agent is None or agent.get("deleted_at") is not None or agent["owner_user_id"] != pin["owner_user_id"]:
        return "the lent approver agent is gone or has a new owner; the workflow has to be activated again"
    result, _ = rights.agent_rights(pin["owner_user_id"], str(agent["slug"]))
    if not result.ok:
        return f"the lent approver agent cannot run: {result.message}"
    if rights.approver_digest(agent) != pin["agent_digest"]:
        return "the lent approver agent was changed after the workflow was activated; reactivate the workflow"
    live = {r["id"]: r for r in workflow_authority_repo().live_consents(artifact_id, datetime.now(UTC))}
    row = live.get(pin["consent_id"])
    if (
        row is None
        or row["person_user_id"] != pin["owner_user_id"]
        or not covers((row.get("scope") or {}).get("operations"), f"{APPROVE_PREFIX}{step_name}")
    ):
        return "the person who lent the approver agent withdrew the consent or it expired"
    return None
