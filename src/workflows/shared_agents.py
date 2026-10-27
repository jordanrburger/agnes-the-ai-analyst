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
    row["_ai_config"] = dict(config) if config else config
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
    digest: str | None,
) -> str | None:
    if not enabled():
        return "using another person's agent in a workflow is switched off"
    if agent is None or agent.get("deleted_at") is not None or agent["owner_user_id"] != pin["owner_user_id"]:
        return "the lent approver agent is gone or has a new owner; the workflow has to be activated again"
    if not lender_active:
        return "the person who lent the approver agent is no longer an active account"
    if str(agent.get("status") or "draft") != "ready" or paused:
        return "the lent approver agent is not ready or is paused"
    if digest is None:
        return "the lent approver agent cannot run"
    if digest != pin["agent_digest"]:
        return "the lent approver agent was changed after the workflow was activated; reactivate the workflow"
    operations = (consent or {}).get("scope", {}).get("operations")
    if (
        consent is None
        or consent["person_user_id"] != pin["owner_user_id"]
        or not all(covers(operations, f"{APPROVE_PREFIX}{step}") for step in steps)
    ):
        return "the person who lent the approver agent withdrew the consent or it expired"
    return None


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
    snapshot: ApproverSnapshot | None = None
    try:
        snapshot = approver_snapshot(agent)
    except ApproverUnavailable as exc:
        return f"the lent approver agent cannot run: {exc}", None
    live = {r["id"]: r for r in workflow_authority_repo().live_consents(artifact_id, datetime.now(UTC))}
    problem = pin_problem(
        pin=pin,
        agent=agent,
        paused=agent_pauses_repo().is_paused(agent["id"]),
        lender_active=rights.user_is_active(pin["owner_user_id"]),
        consent=live.get(pin["consent_id"]),
        steps=[step_name],
        digest=snapshot.digest,
    )
    return problem, (None if problem else snapshot)


def agent_fingerprint_in(conn: Any, agent_id: str) -> dict[str, Any]:
    from sqlalchemy import text

    row = (
        conn.execute(
            text(
                "SELECT owner_user_id, system_prompt, model, status, deleted_at, updated_at FROM agents WHERE id = :a"
            ),
            {"a": agent_id},
        )
        .mappings()
        .first()
    )
    mode = conn.execute(
        text("SELECT source_mode, updated_at FROM instance_templates WHERE key = :k"), {"k": f"agent:{agent_id}"}
    ).first()
    bound = conn.execute(
        text("SELECT artifact_id, bound_at FROM agent_instruction_artifacts WHERE agent_id = :a"), {"a": agent_id}
    ).first()
    artifact_id = bound[0] if bound is not None else None
    artifact = (
        conn.execute(text("SELECT head_version, status FROM artifacts WHERE id = :a"), {"a": artifact_id})
        .mappings()
        .first()
        if artifact_id
        else None
    )
    head = dict(artifact) if artifact is not None else None
    return {
        "agent": {k: str(v) for k, v in dict(row).items()} if row is not None else None,
        "mode": [str(v) for v in mode] if mode is not None else None,
        "artifact_id": artifact_id,
        "bound_at": str(bound[1]) if bound is not None else None,
        "head_version": head,
    }


def verify_lent_approvals(inv: dict[str, Any]) -> dict[str, dict[str, Any]]:
    from src.repositories import (
        agents_repo,
        workflow_activations_repo,
        workflow_approvals_repo,
        workflow_runs_repo,
        workflows_repo,
    )
    from src.workflows.errors import AuthorityRevoked

    rows = [
        r
        for r in workflow_approvals_repo().for_invocation(inv["id"])
        if r.get("approver_agent_id") and r["state"] in ("approved", "consumed")
    ]
    verified: dict[str, dict[str, Any]] = {}
    if not rows:
        return verified
    run = workflow_runs_repo().get(inv["run_id"])
    activation = workflow_activations_repo().get(run["activation_id"]) if run else None
    pins = ((activation or {}).get("pins") or {}).get("approver_agents") or {}
    for agent_id in {str(r["approver_agent_id"]) for r in rows}:
        pin = next((p for p in pins.values() if p.get("agent_id") == agent_id), None)
        if pin is None:
            continue
        with workflows_repo().engine.connect() as conn:
            before = agent_fingerprint_in(conn, agent_id)
        agent = agents_repo().get_by_id(agent_id)
        if agent is None:
            continue
        digest: str | None = None
        try:
            digest = approver_snapshot(agent).digest
        except ApproverUnavailable:
            digest = None
        with workflows_repo().engine.connect() as conn:
            fingerprint = agent_fingerprint_in(conn, agent_id)
        if fingerprint != before:
            raise AuthorityRevoked("the lent approver agent changed while the claim was prepared; try again")
        if digest is not None and digest != pin["agent_digest"]:
            raise AuthorityRevoked(
                "the lent approver agent was changed after the workflow was activated; reactivate the workflow"
            )
        verified[agent_id] = {"digest": digest, "fingerprint": fingerprint}
    return verified


def live_shared_problem(owner_user_id: str, agent_id: str) -> str | None:
    if not enabled():
        return "using another person's agent in a workflow is switched off"
    if not rights.agent_shared_with(owner_user_id, agent_id):
        return "the agent is not shared with the workflow's owner"
    return None


def _claim_unreadable_by(claim: Any, user: dict[str, Any]) -> bool:
    from src.workflows.engine.runs import authorize_agent_run

    try:
        authorize_agent_run(user, str(user["id"]), f"{claim.root_run_id}:{claim.run_id}")
    except Exception:
        return True
    return False


def workflow_session_blocked(session: Any, user: dict[str, Any]) -> bool:
    from src.agent_action_policy import is_workflow_step_session
    from src.workflows.agent_claims import StepClaim

    if session is None or not is_workflow_step_session(session):
        return False
    claim = StepClaim.from_context(getattr(session, "profile_context", None))
    if claim is None:
        return True
    return _claim_unreadable_by(claim, user)


def job_event_blocked(job_id: Any) -> bool:
    if not job_id:
        return False
    from src.repositories import jobs_repo

    job = jobs_repo().get(str(job_id))
    return job is not None and agent_owner_blocked_for_job(job.get("payload_json"))


def agent_owner_blocked_for_job(payload: dict[str, Any] | None) -> bool:
    from src.workflows.agent_claims import StepClaim

    claim = StepClaim.from_context((payload or {}).get("workflow_step"))
    if claim is None or not claim.agent_owner_user_id or claim.agent_owner_user_id == claim.owner_user_id:
        return False
    return _claim_unreadable_by(claim, {"id": claim.agent_owner_user_id})
