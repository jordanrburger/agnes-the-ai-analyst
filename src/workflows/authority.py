from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from src.repositories.artifact_access_ends_pg import group_live, user_live
from src.workflows import consents as consent_rules
from src.workflows import contracts as contract_registry
from src.workflows import definition_view as view
from src.workflows import rights, shared_agents

logger = logging.getLogger(__name__)

NUMERIC_LIMITS = ("max_turns", "tool_timeout_s", "run_budget_usd")
CURRENT_LIMITS = ("run_budget_usd",)


@dataclass(frozen=True)
class Operation:
    run_id: str
    contract: str
    operation: str | None = None
    connection: str | None = None
    resources: tuple[str, ...] = ()
    outputs: dict[str, tuple[str, ...]] | None = None
    agent_slug: str | None = None
    step: str | None = None


@dataclass(frozen=True)
class Denial:
    code: str
    message: str


@dataclass(frozen=True)
class AuthorityDecision:
    allowed: bool
    code: str
    message: str
    credential_subject_user_id: str | None = None
    consent_id: str | None = None
    activation_id: str | None = None
    authority_epoch: int | None = None
    limits: dict[str, Any] = field(default_factory=dict)
    denials: tuple[Denial, ...] = ()

    def public(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "code": self.code,
            "message": self.message,
            "credential_subject_user_id": self.credential_subject_user_id,
            "consent_id": self.consent_id,
            "activation_id": self.activation_id,
            "authority_epoch": self.authority_epoch,
            "limits": self.limits,
            "denials": [{"code": d.code, "message": d.message} for d in self.denials],
        }


def deny(code: str, message: str) -> AuthorityDecision:
    return AuthorityDecision(allowed=False, code=code, message=message, denials=(Denial(code, message),))


def authorize_operation(op: Operation, *, now: datetime | None = None) -> AuthorityDecision:
    clock = now or datetime.now(UTC)
    try:
        return _authorize(op, clock)
    except Exception:
        logger.exception("workflow authority check failed for run %s", op.run_id)
        return deny("authority_check_failed", "the authority check could not finish, so the operation is refused")


def intersect_profiles(
    pinned: dict[str, Any] | None, current: dict[str, Any] | None, *, follow: tuple[str, ...] = ()
) -> tuple[dict[str, Any], list[str]]:
    pinned = pinned or {}
    current = current or {}
    problems: list[str] = []
    out: dict[str, Any] = {}
    for name in NUMERIC_LIMITS:
        sources = (current,) if name in follow else (pinned, current)
        values = [v for v in (source.get(name) for source in sources) if v is not None]
        if values:
            out[name] = min(values)
    a, b = pinned.get("egress_allow"), current.get("egress_allow")
    if a is not None or b is not None:
        hosts_a = {h.lower() for h in a} if a is not None else None
        hosts_b = {h.lower() for h in b} if b is not None else None
        if hosts_a is None:
            out["egress_allow"] = sorted(hosts_b or [])
        elif hosts_b is None:
            out["egress_allow"] = sorted(hosts_a)
        else:
            out["egress_allow"] = sorted(hosts_a & hosts_b)
    template_a, template_b = pinned.get("sandbox_template"), current.get("sandbox_template")
    if template_a and template_b and template_a != template_b:
        problems.append(f"the sandbox template changed from {template_a} to {template_b}")
    elif template_a or template_b:
        out["sandbox_template"] = template_a or template_b
    return out, problems


class _Gate:
    def __init__(self) -> None:
        self.denials: list[Denial] = []

    def refuse(self, code: str, message: str) -> None:
        self.denials.append(Denial(code, message))


def _authorize(op: Operation, now: datetime) -> AuthorityDecision:
    from app.instance_config import get_agent_workflows_works
    from src.repositories import (
        workflow_activations_repo,
        workflow_authority_repo,
        workflow_runs_repo,
        workflows_repo,
    )

    if not get_agent_workflows_works():
        return deny("feature_disabled", "workflows are turned off")
    run = workflow_runs_repo().get(op.run_id)
    if run is None:
        return deny("run_unknown", "no such run")
    activation = workflow_activations_repo().get(run["activation_id"])
    workflow = workflows_repo().get(run["artifact_id"])
    if activation is None or workflow is None:
        return deny("activation_unknown", "the run's activation or workflow no longer exists")
    version = workflows_repo().get_version(activation["artifact_id"], activation["version_number"])
    if version is None or version["digest"] != activation["definition_digest"]:
        return deny("version_unknown", "the activated version cannot be read")
    definition = version["definition"]
    contract = contract_registry.get_contract(op.contract)
    if contract is None:
        return deny("contract_unknown", f"{op.contract} has no action contract")

    gate = _Gate()
    _check_activation(gate, activation, workflow, run)
    owner = workflow["owner_user_id"]
    if not rights.user_is_active(owner):
        gate.refuse("owner_inactive", "the workflow's owner is not an active account")
    _check_contract(gate, contract, activation)
    contract = view.effective_contract(definition, op.step, contract)
    _check_instance(gate, contract, owner)

    if op.operation not in (None, contract.name):
        gate.refuse("operation_mismatch", f"{contract.name} is the only operation this contract performs")
    if op.connection is not None and not _names_connection(op.connection, contract.provider, activation):
        gate.refuse("connection_mismatch", f"{contract.name} runs on the {contract.provider} connection")
    operation = contract.name
    connection = contract.provider
    if op.step is None or contract.name not in view.step_contracts(definition, op.step):
        gate.refuse("step_contract_mismatch", f"step {op.step} does not declare {contract.name}")
    subject = owner
    consent_id: str | None = None
    if contract.credential_source != "owner_service":
        pins = [
            p
            for p in (activation["pins"] or {}).get("consents") or []
            if rights.norm_connection(p["connection"]) == rights.norm_connection(connection)
        ]
        if pins:
            pin = next((p for p in pins if consent_rules.operation_matches(p["operations"], operation)), None)
            live = {r["id"]: r for r in workflow_authority_repo().live_consents(activation["artifact_id"], now)}
            row = live.get(pin["consent_id"]) if pin else None
            if pin is None:
                gate.refuse("consent_scope", f"no consent covers {operation}")
            elif row is None or row["person_user_id"] != pin["person_user_id"]:
                subject = pin["person_user_id"]
                gate.refuse("consent_not_live", "the consent this workflow runs under was revoked or has expired")
            else:
                subject = row["person_user_id"]
                consent_id = row["id"]
                problem = _scope_problem(row, operation, op)
                if problem:
                    gate.refuse("consent_scope", problem)
    _check_subject(gate, subject, contract, connection, op, activation)
    if contract.switch is not None and not contract_registry.switch_on(contract):
        gate.refuse("feature_disabled", f"{contract.name} is turned off on this instance")
    if contract.sender_binding is not None:
        _check_sender(gate, definition, activation, owner, contract, subject, op, now)
    _check_destinations(gate, definition, contract, op)
    limits: dict[str, Any] = {}
    if contract.name == "agent.start" or op.agent_slug:
        limits = _check_agent(gate, definition, activation, owner, op)

    if gate.denials:
        first = gate.denials[0]
        return AuthorityDecision(
            allowed=False,
            code=first.code,
            message=first.message,
            credential_subject_user_id=subject,
            consent_id=consent_id,
            activation_id=activation["id"],
            authority_epoch=int(workflow["authority_epoch"]),
            denials=tuple(gate.denials),
        )
    return AuthorityDecision(
        allowed=True,
        code="ok",
        message="",
        credential_subject_user_id=subject,
        consent_id=consent_id,
        activation_id=activation["id"],
        authority_epoch=int(workflow["authority_epoch"]),
        limits=limits,
    )


def _check_activation(gate: _Gate, activation: dict[str, Any], workflow: dict[str, Any], run: dict[str, Any]) -> None:
    from src.repositories import workflow_activations_repo
    from src.workflows.locks import activation_runs

    if not activation_runs(activation["state"], run.get("mode")):
        gate.refuse("activation_inactive", "the activation is no longer the active one")
    elif activation["state"] == "active":
        current = workflow_activations_repo().get_active(activation["artifact_id"])
        if current is None or current["id"] != activation["id"]:
            gate.refuse("activation_inactive", "the activation is no longer the active one")
    if workflow["paused_at"] is not None:
        gate.refuse("workflow_paused", f"the workflow is paused ({workflow['paused_reason']})")
    epoch = int(workflow["authority_epoch"])
    if int(activation["authority_epoch"]) != epoch or int(run["authority_epoch"]) != epoch:
        gate.refuse(
            "epoch_mismatch", "authority changed since the workflow was activated; it has to be activated again"
        )
    if activation["owner_user_id"] != workflow["owner_user_id"] or run["owner_user_id"] != workflow["owner_user_id"]:
        gate.refuse("owner_changed", "the workflow has a new owner and has to be activated again")


def _check_instance(gate: _Gate, contract: Any, owner: str | None) -> None:
    from src.workflows import exposure
    from src.workflows.instance_definition import INSTANCE_ACTIONS

    if exposure.is_instance_owner(owner) and contract.name not in INSTANCE_ACTIONS:
        gate.refuse(
            "instance_action_refused", f"a service workflow may only start its granted job, not {contract.name}"
        )


def _check_contract(gate: _Gate, contract: Any, activation: dict[str, Any]) -> None:
    pinned = ((activation["pins"] or {}).get("contracts") or {}).get(contract.name)
    if pinned is None:
        gate.refuse("contract_not_pinned", f"{contract.name} was not part of the activation")
    elif not contract.pin_matches(pinned):
        gate.refuse("contract_drift", f"the contract of {contract.name} changed since the activation")


def _scope_problem(row: dict[str, Any], operation: str, op: Operation) -> str | None:
    return consent_rules.scope_allows(row.get("scope") or {}, operation, op.resources, op.outputs)


def _check_subject(
    gate: _Gate, subject: str, contract: Any, connection: str, op: Operation, activation: dict[str, Any]
) -> str | None:
    source_id: str | None = None
    if not rights.user_is_active(subject):
        gate.refuse("subject_inactive", "the person whose connection this uses is not an active account")
        return None
    if contract.credential_source != "owner_service":
        pinned = _pinned_source(activation, contract.provider)
        if pinned is None:
            gate.refuse("connection_not_pinned", f"{contract.provider} was not pinned by the activation")
        else:
            access = rights.source_rights(subject, pinned)
            source_id = access.source_id
            if not access.ok:
                gate.refuse(access.code, access.message)
            else:
                from src.repositories import workflows_repo

                with workflows_repo().engine.connect() as probe:
                    gap = rights.mutating_tool_gap(probe, pinned, subject, contract)
                    if contract.name == contract_registry.TOOL_READ and contract.mcp_tool:
                        read_gap = rights.read_tool_gap(probe, pinned, subject, contract.mcp_tool)
                        if read_gap:
                            gate.refuse("tool_not_readable", read_gap)
                if gap:
                    gate.refuse("mutating_tool_not_granted", gap)
    if contract.audience_kind == "artifact" and contract.effect == "write":
        for resource in op.resources:
            access = rights.artifact_rights(subject, resource, "manage")
            if not access.ok:
                gate.refuse(access.code, access.message)
    return source_id


def _check_sender(
    gate: _Gate,
    definition: dict[str, Any],
    activation: dict[str, Any],
    owner: str,
    contract: Any,
    subject: str,
    op: Operation,
    now: datetime,
) -> None:
    from src.repositories import workflow_authority_repo
    from src.workflows import sender_identity

    live = workflow_authority_repo().live_consents(activation["artifact_id"], now)
    resources = tuple(op.resources) if contract.name == sender_identity.SEND_CONTRACT else ()
    problem = sender_identity.authorize_problem(activation, definition, owner, live, resources)
    if problem is not None:
        gate.refuse(*problem)
        return


def _check_destinations(gate: _Gate, definition: dict[str, Any], contract: Any, op: Operation) -> None:
    if not contract.destinations or contract.via == "agent_step" or contract.derived_sources:
        return
    if not op.resources or op.step is None:
        gate.refuse("destination_missing", "the destination of this operation was not stated")
        return
    allowed = view.step_destinations(definition, op.step, contract.name)
    if allowed is None:
        gate.refuse("step_unknown", f"step {op.step} does not use {contract.name}")
        return
    for resource in op.resources:
        if resource not in allowed:
            gate.refuse("destination_not_bound", f"{resource} is not a destination this step is bound to")


def _check_agent(
    gate: _Gate, definition: dict[str, Any], activation: dict[str, Any], owner: str, op: Operation
) -> dict[str, Any]:
    from app.agent_execution_policy import get_execution_policy, load_effective_profile
    from src.workflows.profiles import compose_step_profile

    if op.step is None or op.agent_slug is None:
        gate.refuse("agent_unspecified", "an agent operation names its step and agent")
        return {}
    snapshot = ((activation["execution_snapshot"] or {}).get("agents") or {}).get(op.step)
    step = next((s for s in view.agent_steps(definition) if s.name == op.step), None)
    if snapshot is None or step is None or snapshot.get("slug") != op.agent_slug or step.slug != op.agent_slug:
        gate.refuse("agent_not_activated", f"agent {op.agent_slug} was not activated for step {op.step}")
        return {}
    result, agent = rights.agent_rights(
        owner, snapshot.get("exec_slug") or op.agent_slug, allow_managed=bool(snapshot.get("exec_slug"))
    )
    if not result.ok or agent is None:
        gate.refuse(result.code, result.message)
        return {}
    borrowed = snapshot.get("borrowed")
    if borrowed:
        problem = shared_agents.borrow_problem(borrowed)
        if problem:
            gate.refuse("agent_loan_ended", problem)
            return {}
    if agent["id"] != snapshot.get("agent_id") or rights.agent_digest(agent) != snapshot.get("agent_digest"):
        gate.refuse(
            "agent_changed",
            f"agent {op.agent_slug} or its instructions were edited since the workflow was activated; reactivate it",
        )
        return {}
    try:
        fresh = load_effective_profile(agent["id"], strict=True)
        follow = () if snapshot.get("borrowed") else CURRENT_LIMITS
    except Exception:
        logger.warning("the execution profile of agent %s could not be read", agent["id"], exc_info=True)
        fresh, follow = None, ()
    current = compose_step_profile(fresh, step.profile)
    limits, problems = intersect_profiles(snapshot.get("profile"), current, follow=follow)
    for problem in problems:
        gate.refuse("profile_changed", problem)
    template = limits.get("sandbox_template")
    allowed_templates = get_execution_policy().allowed_templates
    if template and template not in allowed_templates:
        gate.refuse("template_not_allowed", f"sandbox template {template} is no longer allowed")
    return limits


def _pinned_source(activation: dict[str, Any], provider: str) -> str | None:
    return ((activation["pins"] or {}).get("connections") or {}).get(rights.norm_connection(provider))


def _names_connection(given: str, provider: str, activation: dict[str, Any]) -> bool:
    if rights.norm_connection(given) == rights.norm_connection(provider):
        return True
    pinned = _pinned_source(activation, provider)
    if pinned is None:
        return False
    source = rights.find_connection(provider)
    return given == pinned or (source is not None and given == source["name"])


def _permitted(pins: dict[str, Any], contract: Any, owner: str) -> tuple[str, dict[str, Any] | None]:
    from src.workflows.errors import AuthorityRevoked

    if contract.credential_source == "owner_service":
        return owner, None
    wanted = rights.norm_connection(contract.provider)
    lent = [p for p in pins.get("consents") or [] if rights.norm_connection(p["connection"]) == wanted]
    if not lent:
        return owner, None
    pin = next((p for p in lent if consent_rules.operation_matches(p["operations"], contract.name)), None)
    if pin is None:
        raise AuthorityRevoked(f"no consent covers {contract.name}")
    return pin["person_user_id"], pin


def _step_of(conn: Any, inv: Any) -> str | None:
    step_run_id = inv.get("step_run_id") if hasattr(inv, "get") else None
    if not step_run_id:
        return None
    if conn is not None:
        from sqlalchemy import text

        return conn.execute(
            text("SELECT step_path FROM workflow_step_runs WHERE id = :id"), {"id": step_run_id}
        ).scalar()
    from src.repositories import workflow_engine_repo

    return (workflow_engine_repo().get_step(step_run_id) or {}).get("step_path")


def claim_precheck(inv: Any) -> None:
    from src.repositories import workflow_activations_repo, workflow_runs_repo, workflows_repo
    from src.workflows.errors import AuthorityRevoked

    contract = contract_registry.get_contract(inv["contract_name"])
    run = workflow_runs_repo().get(inv["run_id"])
    if contract is None or run is None:
        raise AuthorityRevoked("the invocation's contract or run is gone")
    activation = workflow_activations_repo().get(run["activation_id"])
    workflow = workflows_repo().get(run["artifact_id"])
    version = (
        workflows_repo().get_version(activation["artifact_id"], activation["version_number"]) if activation else None
    )
    if activation is None or workflow is None or version is None:
        raise AuthorityRevoked("the run's activation is gone")
    contract = view.effective_contract(version["definition"] or {}, _step_of(None, inv), contract)
    subject, _pin = _permitted(activation["pins"] or {}, contract, workflow["owner_user_id"])
    if contract.credential_source == "owner_service":
        return
    source_id = _pinned_source(activation, contract.provider)
    if source_id is None:
        raise AuthorityRevoked(f"{contract.provider} was not pinned by the activation")
    access = rights.source_rights(subject, source_id)
    if not access.ok:
        raise AuthorityRevoked(access.message)


def _check_approver_pins(conn: Any, inv: dict[str, Any], head: Any) -> None:
    from sqlalchemy import text

    from src.workflows.errors import AuthorityRevoked

    pinned = (head["execution_snapshot"] or {}).get("approvers") or {}
    if not pinned:
        return
    by_agent = {pin.get("agent_id"): pin for pin in pinned.values() if isinstance(pin, dict)}
    rows = conn.execute(
        text(
            "SELECT DISTINCT approver_agent_id FROM workflow_approvals WHERE invocation_id = :id "
            "AND policy = 'agent' AND state IN ('approved', 'consumed')"
        ),
        {"id": inv["id"]},
    ).scalars()
    for agent_id in rows:
        pin = by_agent.get(agent_id)
        agent = conn.execute(text("SELECT * FROM agents WHERE id = :id"), {"id": agent_id}).mappings().first()
        if (
            pin is None
            or agent is None
            or agent["deleted_at"] is not None
            or rights.agent_digest(dict(agent)) != pin.get("digest")
        ):
            raise AuthorityRevoked("the approver agent is not the one pinned at activation, or it changed")


def _check_approvers_runnable(conn: Any, inv: dict[str, Any]) -> None:
    from sqlalchemy import text

    from src.workflows.errors import AuthorityRevoked

    rows = conn.execute(
        text(
            "SELECT DISTINCT approver_agent_id FROM workflow_approvals WHERE invocation_id = :id "
            "AND policy = 'agent' AND state IN ('approved', 'consumed') AND approver_agent_id IS NOT NULL"
        ),
        {"id": inv["id"]},
    ).scalars()
    for agent_id in rows:
        agent = conn.execute(text("SELECT status, deleted_at FROM agents WHERE id = :id"), {"id": agent_id}).first()
        paused = conn.execute(text("SELECT 1 FROM agent_pauses WHERE agent_id = :id"), {"id": agent_id}).first()
        if agent is None or agent[1] is not None or str(agent[0] or "draft") != "ready" or paused is not None:
            raise AuthorityRevoked("the approver agent is paused, not ready or gone")


def claim_check(conn: Any, inv: Any) -> None:
    from sqlalchemy import text

    from src.grant_scopes import EVERYONE
    from src.workflows.errors import AuthorityRevoked

    contract = contract_registry.get_contract(inv["contract_name"])
    if contract is None:
        raise AuthorityRevoked(f"{inv['contract_name']} has no action contract")
    head = (
        conn.execute(
            text(
                "SELECT w.owner_user_id, r.artifact_id, a.pins, a.execution_snapshot, v.definition FROM workflow_runs r "
                "JOIN workflows w ON w.artifact_id = r.artifact_id "
                "JOIN workflow_activations a ON a.id = r.activation_id "
                "JOIN workflow_versions v ON v.artifact_id = a.artifact_id AND v.version_number = a.version_number "
                "WHERE r.id = :run"
            ),
            {"run": inv["run_id"]},
        )
        .mappings()
        .first()
    )
    if head is None or head["owner_user_id"] is None:
        raise AuthorityRevoked("the run's workflow is gone or has no owner")
    pins = head["pins"] or {}
    _check_approvers_runnable(conn, inv)
    _check_approver_pins(conn, inv, head)
    if not contract.pin_matches((pins.get("contracts") or {}).get(contract.name)):
        raise AuthorityRevoked(f"{contract.name} is not part of the activation as it is now")
    if contract.switch is not None and not contract_registry.switch_on(contract):
        raise AuthorityRevoked(f"{contract.name} is turned off on this instance")
    contract = view.effective_contract(head["definition"] or {}, _step_of(conn, inv), contract)
    if contract.name == "email.send":
        from src.workflows import sender_identity

        live_rows = [
            dict(r)
            for r in conn.execute(
                text(
                    "SELECT * FROM workflow_consents WHERE artifact_id = :a AND revoked_at IS NULL "
                    "AND (expires_at IS NULL OR expires_at > clock_timestamp())"
                ),
                {"a": head["artifact_id"]},
            ).mappings()
        ]
        problem = sender_identity.authorize_problem(
            {"artifact_id": head["artifact_id"], "pins": pins}, head["definition"], head["owner_user_id"], live_rows, ()
        )
        if problem is not None:
            raise AuthorityRevoked(problem[1])
    permitted, pin = _permitted(pins, contract, head["owner_user_id"])
    subject = inv["credential_subject_user_id"]
    if subject is None and contract.credential_source == "owner_service":
        subject = permitted
    if subject != permitted:
        raise AuthorityRevoked("the invocation names a credential subject the activation does not allow")
    for account in {subject, head["owner_user_id"]}:
        active = conn.execute(text("SELECT active FROM users WHERE id = :u"), {"u": account}).scalar()
        if active is False or active is None:
            raise AuthorityRevoked("the workflow's owner or the person whose credentials this uses is not active")
    if pin is None and inv["consent_id"] is not None:
        raise AuthorityRevoked("the invocation carries a consent the activation does not pin")
    if pin is not None:
        if inv["consent_id"] != pin["consent_id"]:
            raise AuthorityRevoked("this connection is lent under a consent the invocation does not carry")
        live = conn.execute(
            text(
                "SELECT 1 FROM workflow_consents WHERE id = :id AND revoked_at IS NULL "
                "AND (expires_at IS NULL OR expires_at > clock_timestamp())"
            ),
            {"id": pin["consent_id"]},
        ).first()
        if live is None:
            raise AuthorityRevoked("the consent was revoked or has expired")
    _borrowed_approvers_check(conn, inv, pins)
    if contract.credential_source != "owner_service":
        source_id = (pins.get("connections") or {}).get(rights.norm_connection(contract.provider))
        source = (
            conn.execute(text("SELECT enabled, scope FROM mcp_sources WHERE id = :s"), {"s": source_id})
            .mappings()
            .first()
            if source_id
            else None
        )
        if source is None or source["enabled"] is False:
            raise AuthorityRevoked("the connection is gone or turned off")
        if str(source["scope"] or "shared") == "per_user":
            from src.repositories import mcp_sources_repo

            if not rights.person_connected(mcp_sources_repo().get(source_id) or dict(source), subject):
                raise AuthorityRevoked("the person disconnected their account")
        visible = conn.execute(
            text(
                "SELECT NOT EXISTS (SELECT 1 FROM resource_grants WHERE resource_type = 'mcp_source' "
                "AND resource_id = :s) OR EXISTS (SELECT 1 FROM resource_grants g WHERE g.resource_type = "
                "'mcp_source' AND g.resource_id = :s AND (g.scope = :everyone OR g.group_id IN "
                "(SELECT group_id FROM user_group_members WHERE user_id = :u)))"
            ),
            {"s": source_id, "u": subject, "everyone": EVERYONE},
        ).scalar()
        if not visible:
            raise AuthorityRevoked("the connection is no longer granted to this person")
        gap = rights.mutating_tool_gap(conn, str(source_id), subject, contract)
        if gap:
            raise AuthorityRevoked(gap)
    if contract.name == "artifact.update":
        definition = head["definition"]
        for step, name, _input in view.call_steps(definition):
            if name != "artifact.update":
                continue
            for artifact in view.step_destinations(definition, step, name) or ():
                manages = conn.execute(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM artifacts WHERE id = :a AND owner_user_id = :u AND import_state IS NULL) "
                        "OR EXISTS (SELECT 1 FROM artifacts t WHERE t.id = :a AND t.status <> 'trashed' AND t.import_state IS NULL AND ("
                        "EXISTS (SELECT 1 FROM artifact_user_grants x WHERE x.artifact_id = t.id AND x.user_id = :u "
                        f"AND x.level = 'manage' AND {user_live('x.artifact_id', 'x.user_id')}) "
                        "OR EXISTS (SELECT 1 FROM artifact_grants g JOIN user_group_members m "
                        "ON m.group_id = g.group_id WHERE g.artifact_id = t.id AND m.user_id = :u "
                        f"AND g.level = 'manage' AND {group_live('g.artifact_id', 'g.group_id')})))"
                    ),
                    {"a": artifact, "u": head["owner_user_id"]},
                ).scalar()
                if not manages:
                    raise AuthorityRevoked(f"the owner can no longer change artifact {artifact}")
    if contract.name == "agent.start":
        for snap in ((head["execution_snapshot"] or {}).get("agents") or {}).values():
            agent = (
                conn.execute(text("SELECT * FROM agents WHERE id = :id"), {"id": snap["agent_id"]}).mappings().first()
            )
            paused = conn.execute(
                text("SELECT 1 FROM agent_pauses WHERE agent_id = :id"), {"id": snap["agent_id"]}
            ).first()
            if (
                agent is None
                or agent["deleted_at"] is not None
                or str(agent["status"] or "draft") != "ready"
                or paused is not None
                or agent["owner_user_id"] != head["owner_user_id"]
                or (snap.get("exec_slug") or snap.get("slug")) not in (agent["slug"], agent["id"])
                or rights.agent_digest(dict(agent)) != snap["agent_digest"]
            ):
                raise AuthorityRevoked(f"agent {snap.get('slug')} changed, was paused or is gone")
            borrowed = snap.get("borrowed")
            if borrowed:
                problem = shared_agents.borrow_problem(borrowed, conn)
                if problem:
                    raise AuthorityRevoked(problem)


def _borrowed_approvers_check(conn: Any, inv: Any, pins: dict[str, Any]) -> None:
    from sqlalchemy import text

    from src.workflows.errors import AuthorityRevoked

    borrowed = {p["agent_id"]: p for p in (pins.get("borrowed_agents") or {}).values()}
    if not borrowed:
        return
    agent_ids = (
        conn.execute(
            text(
                "SELECT DISTINCT approver_agent_id FROM workflow_approvals WHERE invocation_id = :i "
                "AND approver_agent_id IS NOT NULL AND state IN ('approved', 'consumed')"
            ),
            {"i": inv["id"]},
        )
        .scalars()
        .all()
    )
    for agent_id in agent_ids:
        pin = borrowed.get(agent_id)
        if pin is None:
            continue
        problem = shared_agents.borrow_problem(pin, conn)
        if problem:
            raise AuthorityRevoked(problem)
