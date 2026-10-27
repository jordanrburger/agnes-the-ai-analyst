from __future__ import annotations

import hashlib
import json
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


class ApproverUnavailable(Exception):
    pass


@dataclass(frozen=True)
class ApproverSnapshot:
    digest: str
    agent: dict[str, Any]


def approver_snapshot(agent: dict[str, Any]) -> ApproverSnapshot:
    from connectors.llm.factory import _load_ai_config_or_none
    from src.voice import instructions as ins
    from src.workflows import approvals

    config = _load_ai_config_or_none()
    row = dict(agent)
    inline = str(row.get("system_prompt") or "").strip()
    source: dict[str, Any] | None = None
    text = ""
    if ins.bound_artifact_id(row) is not None:
        try:
            resolved = ins.resolve_agent_instructions(row)
        except ins.InstructionsUnavailable as exc:
            raise ApproverUnavailable(f"the approver agent's instructions are unavailable ({exc.code})") from exc
        text = resolved.text.strip()
        source = {"artifact_id": resolved.artifact_id, "version": resolved.version, "sha256": resolved.sha256}
    combined = "\n\n".join(part for part in (inline, text) if part)
    row["system_prompt"] = combined
    problem = approvals.approver_agent_problem(row, config)
    if problem:
        raise ApproverUnavailable(problem)
    model = approvals.approver_model(row, config)
    row["_effective_model"] = model
    payload = json.dumps(
        {
            "system_prompt": combined,
            "model": model,
            "provider": str((config or {}).get("provider") or "anthropic").lower(),
            "instructions": source,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return ApproverSnapshot("sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest(), row)


def approver_digest(agent: dict[str, Any]) -> str:
    return approver_snapshot(agent).digest


def consent_problem(row: dict[str, Any], agent: dict[str, Any], req: LentRequirement, digest: str) -> str | None:
    scope = row.get("scope") or {}
    if scope.get("kind") != CONSENT_KIND:
        return "approver_consent_missing"
    if not all(covers(scope.get("operations"), op) for op in req.operations):
        return "approver_consent_missing"
    if scope.get("agent_id") != agent["id"] or scope.get("agent_digest") != digest:
        return "approver_agent_changed"
    return None


def pin_problem(
    *,
    pin: dict[str, Any],
    agent: dict[str, Any] | None,
    paused: bool,
    lender_active: bool,
    consent: dict[str, Any] | None,
    steps: list[str],
) -> tuple[str | None, ApproverSnapshot | None]:
    if not enabled():
        return "using another person's agent in a workflow is switched off", None
    if agent is None or agent.get("deleted_at") is not None or agent["owner_user_id"] != pin["owner_user_id"]:
        return "the lent approver agent is gone or has a new owner; the workflow has to be activated again", None
    if not lender_active:
        return "the person who lent the approver agent is no longer an active account", None
    if str(agent.get("status") or "draft") != "ready" or paused:
        return "the lent approver agent is not ready or is paused", None
    try:
        snapshot = approver_snapshot(agent)
    except ApproverUnavailable as exc:
        return f"the lent approver agent cannot run: {exc}", None
    if snapshot.digest != pin["agent_digest"]:
        return "the lent approver agent was changed after the workflow was activated; reactivate the workflow", None
    operations = (consent or {}).get("scope", {}).get("operations")
    if (
        consent is None
        or consent["person_user_id"] != pin["owner_user_id"]
        or not all(covers(operations, f"{APPROVE_PREFIX}{step}") for step in steps)
    ):
        return "the person who lent the approver agent withdrew the consent or it expired", None
    return None, snapshot


def lent_agent_problem(
    *, artifact_id: str, activation_id: str, agent: dict[str, Any], step_name: str
) -> tuple[str | None, ApproverSnapshot | None]:
    from src.repositories import agent_pauses_repo, workflow_activations_repo, workflow_authority_repo

    if not enabled():
        return "using another person's agent in a workflow is switched off", None
    activation = workflow_activations_repo().get(activation_id)
    pins = ((activation or {}).get("pins") or {}).get("approver_agents") or {}
    pin = next((p for p in pins.values() if p.get("agent_id") == agent["id"]), None)
    if pin is None:
        return "this agent was not lent to the workflow by its activation", None
    live = {r["id"]: r for r in workflow_authority_repo().live_consents(artifact_id, datetime.now(UTC))}
    return pin_problem(
        pin=pin,
        agent=agent,
        paused=agent_pauses_repo().is_paused(agent["id"]),
        lender_active=rights.user_is_active(pin["owner_user_id"]),
        consent=live.get(pin["consent_id"]),
        steps=[step_name],
    )


def live_shared_problem(owner_user_id: str, agent_id: str) -> str | None:
    if not enabled():
        return "using another person's agent in a workflow is switched off"
    if not rights.agent_shared_with(owner_user_id, agent_id):
        return "the agent is not shared with the workflow's owner"
    return None
