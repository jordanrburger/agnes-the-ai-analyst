from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any

from src.agent_action_policy import WORKFLOW_STEP_PROFILE, _same_value, is_workflow_step_session

logger = logging.getLogger(__name__)

CLAIM_KEY = "workflow_step"
LIVE_RUN_STATES = ("running", "waiting_for_approval")
RELAY_SCOPES = ("main", "mcp")
NUMERIC_LIMITS = ("max_turns", "tool_timeout_s", "run_budget_usd")
AGNES_TOOL_PREFIX = "mcp__agnes__"
_CLIENT_UNSAFE = re.compile(r"[^A-Za-z0-9_-]")

CLAIM_INVALID = "workflow_step_claim_invalid"
CLAIM_UNAVAILABLE = "workflow_step_claim_unavailable"
CLAIM_ENDED = "workflow_step_ended"
CLAIM_CANCELLED = "workflow_step_cancelled"
CLAIM_PAUSED = "workflow_step_paused"
CLAIM_EPOCH = "workflow_step_authority_changed"
CLAIM_SCOPE = "workflow_step_scope_forbidden"
CLAIM_SWITCH = "workflow_step_switched_off"
CLAIM_ACTIVATION = "workflow_step_activation_inactive"
CLAIM_RETIRING = "workflow_step_round_retired"
CLAIM_RESTRICTED = "workflow_step_restricted"
CLAIM_LOAN = "workflow_step_loan_ended"


_UNSET: Any = object()
_request_state: ContextVar[dict[str, Any] | None] = ContextVar("workflow_step_request", default=None)


@contextmanager
def request_state(session_id: str | None, session: Any, refusal: Any = _UNSET) -> Iterator[None]:
    token = _request_state.set({"session_id": session_id, "session": session, "refusal": refusal})
    try:
        yield
    finally:
        _request_state.reset(token)


def _shared_state(session_id: str | None) -> dict[str, Any] | None:
    state = _request_state.get()
    return state if state is not None and state["session_id"] == session_id else None


class StepClaimRevoked(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class StepClaim:
    agent_id: str
    run_id: str
    root_run_id: str
    step_run_id: str
    step_name: str
    attempt: int
    mode: str
    owner_user_id: str
    authority_epoch: int
    tools: tuple[str, ...]
    tool_ids: tuple[str, ...]
    profile: dict[str, Any] | None
    bound_usd: str | None
    instructions: str | None = None
    agent_digest: str | None = None
    tool_constraints: dict[str, dict[str, Any]] = field(default_factory=dict)
    tool_forbidden: dict[str, list[str]] = field(default_factory=dict)
    loan: dict[str, Any] | None = None
    network: tuple[str, ...] = ()
    data: dict[str, Any] | None = None

    def to_context(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            CLAIM_KEY: {
                "run_id": self.run_id,
                "root_run_id": self.root_run_id,
                "step_run_id": self.step_run_id,
                "step_name": self.step_name,
                "attempt": self.attempt,
                "mode": self.mode,
                "owner_user_id": self.owner_user_id,
                "authority_epoch": self.authority_epoch,
                "tools": list(self.tools),
                "tool_ids": list(self.tool_ids),
                "profile": self.profile,
                "bound_usd": self.bound_usd,
                "instructions": self.instructions,
                "agent_digest": self.agent_digest,
                "tool_constraints": self.tool_constraints,
                "tool_forbidden": self.tool_forbidden,
                "loan": self.loan,
                "network": list(self.network),
                "data": self.data,
            },
        }

    @classmethod
    def from_context(cls, context: Any) -> StepClaim | None:
        if not isinstance(context, Mapping):
            return None
        body = context.get(CLAIM_KEY)
        agent_id = context.get("agent_id")
        if not isinstance(body, Mapping) or not isinstance(agent_id, str) or not agent_id:
            return None
        try:
            tools = body["tools"]
            tool_ids = body["tool_ids"]
            if not isinstance(tools, list) or not isinstance(tool_ids, list):
                return None
            profile = body.get("profile")
            if profile is not None and not isinstance(profile, dict):
                return None
            constraints = body.get("tool_constraints") or {}
            if not isinstance(constraints, dict):
                return None
            forbidden = body.get("tool_forbidden") or {}
            if not isinstance(forbidden, dict):
                return None
            network = body.get("network") or []
            if not isinstance(network, list) or not all(isinstance(h, str) for h in network):
                return None
            data = body.get("data")
            if data is not None and not isinstance(data, dict):
                return None
            return cls(
                agent_id=agent_id,
                run_id=str(body["run_id"]),
                root_run_id=str(body["root_run_id"]),
                step_run_id=str(body["step_run_id"]),
                step_name=str(body["step_name"]),
                attempt=int(body["attempt"]),
                mode=str(body["mode"]),
                owner_user_id=str(body["owner_user_id"]),
                authority_epoch=int(body["authority_epoch"]),
                tools=tuple(str(t) for t in tools),
                tool_ids=tuple(str(t) for t in tool_ids),
                profile=profile,
                bound_usd=None if body.get("bound_usd") is None else str(body["bound_usd"]),
                instructions=body.get("instructions") if isinstance(body.get("instructions"), str) else None,
                agent_digest=body.get("agent_digest") if isinstance(body.get("agent_digest"), str) else None,
                tool_constraints=constraints,
                tool_forbidden={str(k): [str(x) for x in v] for k, v in forbidden.items()},
                loan=body.get("loan") if isinstance(body.get("loan"), dict) else None,
                network=tuple(network),
                data=data,
            )
        except (KeyError, TypeError, ValueError):
            return None


class ManagedSessionRefused(Exception):
    pass


def assert_managed_session_allowed(agent_id: Any, context: Any) -> None:
    from src.agents_managed import is_managed

    if not is_managed(agent_id):
        return
    claim = StepClaim.from_context(context)
    if claim is None or claim.agent_id != agent_id:
        raise ManagedSessionRefused("a managed copy of an agent runs only inside the workflow step it was made for")


def assert_session_may_use_agent(session: Any) -> None:
    if session is None:
        return
    assert_managed_session_allowed(getattr(session, "agent_id", None), getattr(session, "profile_context", None))


def managed_session_refusal(session: Any) -> str | None:
    if session is None or not is_workflow_step_session(session):
        return CLAIM_INVALID
    try:
        assert_session_may_use_agent(session)
        claim = claim_from_session(session)
    except ManagedSessionRefused:
        return CLAIM_INVALID
    except StepClaimRevoked as exc:
        return exc.code
    if claim is None:
        return CLAIM_INVALID
    return live_refusal(claim)


def claim_from_session(session: Any) -> StepClaim | None:
    if session is None or not is_workflow_step_session(session):
        return None
    claim = StepClaim.from_context(getattr(session, "profile_context", None))
    if claim is None or str(getattr(session, "agent_id", "") or "") != claim.agent_id:
        raise StepClaimRevoked(CLAIM_INVALID)
    return claim


def session_of(session_id: str | None) -> Any:
    if not session_id:
        return None
    shared = _shared_state(session_id)
    if shared is not None:
        return shared["session"]
    from src.repositories import chat_session_repo
    from src.request_memo import memoized

    return memoized(("workflow-step-session", session_id), lambda: chat_session_repo().get_session(session_id))


def ticket_session(row: dict[str, Any]) -> Any:
    if "_session" not in row:
        from src.repositories import use_pg

        row["_session"] = session_of(row.get("session_id")) if use_pg() else None
    return row["_session"]


def claim_for_session_id(session_id: str | None) -> StepClaim | None:
    return claim_from_session(session_of(session_id))


def note_step_refusal(session_id: str | None, code: str, tool: str | None = None) -> None:
    if not session_id:
        return
    try:
        if not is_workflow_step_session(session_of(session_id)):
            return
        from src.repositories import agent_runs_repo

        agent_runs_repo().latch_step_refusal(session_id, {"code": code, "tool": tool})
    except Exception:
        logger.warning("workflow step: a refused tool call could not be recorded", exc_info=True)


def _switch_on() -> bool:
    from app.instance_config import get_agent_workflows_works

    return get_agent_workflows_works()


def live_refusal(
    claim: StepClaim, state_reader: Callable[[str, str], dict[str, Any] | None] | None = None
) -> str | None:
    try:
        if not _switch_on():
            return CLAIM_SWITCH
        if state_reader is None:
            from src.repositories import workflow_engine_repo

            state_reader = workflow_engine_repo().step_claim_state
        state = state_reader(claim.run_id, claim.step_run_id)
    except Exception:
        logger.warning("workflow step claim of run %s could not be read", claim.run_id, exc_info=True)
        return CLAIM_UNAVAILABLE
    if state is None:
        return CLAIM_ENDED
    if state["run_cancel"] is not None or state["root_cancel"] is not None:
        return CLAIM_CANCELLED
    if state.get("chain_cancelled"):
        return CLAIM_CANCELLED
    if state["run_state"] not in LIVE_RUN_STATES or state["root_state"] not in LIVE_RUN_STATES:
        return CLAIM_ENDED
    if state["workflow_paused"]:
        return CLAIM_PAUSED
    if state["epoch_moved"] or int(state["run_epoch"]) != claim.authority_epoch:
        return CLAIM_EPOCH
    if state["activation_inactive"]:
        return CLAIM_ACTIVATION
    if state.get("retiring"):
        return CLAIM_RETIRING
    if state["step_state"] != "running" or state["step_finished"] is not None:
        return CLAIM_ENDED
    if state["open_attempt"] is None or int(state["open_attempt"]) != claim.attempt:
        return CLAIM_ENDED
    if claim.loan:
        try:
            from src.workflows.shared_agents import borrow_problem

            if borrow_problem(claim.loan):
                return CLAIM_LOAN
        except Exception:
            logger.warning("workflow step claim of run %s: the loan could not be read", claim.run_id, exc_info=True)
            return CLAIM_UNAVAILABLE
    return None


def ticket_refusal(row: dict[str, Any]) -> str | None:
    session = ticket_session(row)
    try:
        assert_session_may_use_agent(session)
    except ManagedSessionRefused:
        return CLAIM_INVALID
    if session is None or not is_workflow_step_session(session):
        return None
    try:
        claim = claim_from_session(session)
    except StepClaimRevoked as exc:
        return exc.code
    assert claim is not None
    if row.get("scope") not in RELAY_SCOPES:
        return CLAIM_SCOPE
    refusal = live_refusal(claim)
    row["_step_refusal"] = refusal
    return refusal


def refresh_ticket_refusal(row: dict[str, Any]) -> str | None:
    try:
        claim = claim_from_session(row.get("_session"))
    except StepClaimRevoked as exc:
        return exc.code
    if claim is None:
        return None
    refusal = live_refusal(claim)
    row["_step_refusal"] = refusal
    return refusal


def merge_constraints(
    agent_rules: Mapping[str, Mapping[str, Any]] | None, step_rules: Mapping[str, Mapping[str, Any]] | None
) -> dict[str, dict[str, Any]] | None:
    out: dict[str, dict[str, Any]] = {k: dict(v) for k, v in (agent_rules or {}).items()}
    for name, rule in (step_rules or {}).items():
        existing = out.get(name)
        if existing is not None:
            value = rule["fixed"]
            if "fixed" in existing:
                if not _same_value(existing["fixed"], value):
                    return None
            elif not any(_same_value(value, option) for option in existing["allowed"]):
                return None
        out[name] = dict(rule)
    return out


def _agent_policy(agent_id: str) -> dict[str, dict[str, Any]] | None:
    from app.api.mcp_policy import agent_tool_policy

    try:
        return agent_tool_policy(agent_id)
    except Exception as exc:
        raise StepClaimRevoked(CLAIM_UNAVAILABLE) from exc


def step_policy(session_id: str | None, fresh: bool = False) -> tuple[dict[str, dict[str, Any]], StepClaim] | None:
    claim = claim_for_session_id(session_id)
    if claim is None:
        return None
    shared = _shared_state(session_id)
    cached = shared is not None and not fresh and shared["refusal"] is not _UNSET
    refusal = shared["refusal"] if cached else live_refusal(claim)
    if refusal is not None:
        raise StepClaimRevoked(refusal)
    agent_policy = _agent_policy(claim.agent_id)
    policy: dict[str, dict[str, Any]] = {}
    if agent_policy is None:
        return policy, claim
    for tool_id in claim.tool_ids:
        if tool_id not in agent_policy:
            continue
        merged = merge_constraints(agent_policy[tool_id], claim.tool_constraints.get(tool_id) or {})
        if merged is not None:
            policy[tool_id] = merged
    return policy, claim


def admitted_read_tool(session_id: str | None, tool_name: Any) -> str | None:
    if not isinstance(tool_name, str) or not tool_name.startswith(AGNES_TOOL_PREFIX):
        return None
    requested = tool_name[len(AGNES_TOOL_PREFIX) :]
    found = step_policy(session_id)
    if found is None:
        return None
    from src.repositories import mcp_sources_repo, tool_registry_repo

    matches: list[str] = []
    for tool_id in found[0]:
        tool = tool_registry_repo().get(tool_id)
        if tool is None or tool.get("enabled") is False or tool.get("mutating") is not False:
            continue
        source = mcp_sources_repo().get(tool["source_id"])
        if not source:
            continue
        name = f"{source['name']}.{tool['exposed_name']}"
        if requested in (name, _CLIENT_UNSAFE.sub("_", name)):
            matches.append(tool_id)
    return matches[0] if len(matches) == 1 else None


def step_tool_policy(session_id: str | None) -> dict[str, dict[str, Any]] | None:
    found = step_policy(session_id)
    return None if found is None else found[0]


def step_budget_usd(session_id: str | None, session: Any = None) -> float | None:
    if not session_id:
        return None
    claim = claim_from_session(session) if session is not None else claim_for_session_id(session_id)
    if claim is None or claim.bound_usd is None:
        return None
    from app.agent_execution_policy import get_execution_policy, load_effective_profile

    bounds = [float(claim.bound_usd), float(get_execution_policy().run_budget_usd_ceiling)]
    current = (load_effective_profile(claim.agent_id, strict=True) or {}).get("run_budget_usd")
    if current is not None:
        bounds.append(float(current))
    return min(bounds)


def narrow_to_current(claim: StepClaim) -> StepClaim:
    from app.agent_execution_policy import get_execution_policy, load_effective_profile

    from src.workflows import step_network

    policy = get_execution_policy()
    current = load_effective_profile(claim.agent_id, strict=True) or {}
    stored = dict(claim.profile or {})
    template = stored.get("sandbox_template")
    if template and template not in policy.allowed_templates:
        raise StepClaimRevoked(CLAIM_RESTRICTED)
    ceilings = {
        "max_turns": policy.max_turns_ceiling,
        "tool_timeout_s": policy.tool_timeout_s_ceiling,
        "run_budget_usd": policy.run_budget_usd_ceiling,
    }
    profile = dict(stored)
    for name in NUMERIC_LIMITS:
        values = [v for v in (stored.get(name), current.get(name), ceilings[name]) if v is not None]
        profile[name] = min(values)
    network = tuple(step_network.narrow_hosts(claim.network, current))
    profile["egress_allow"] = list(network)
    bound = Decimal(str(profile["run_budget_usd"]))
    if claim.bound_usd is not None:
        bound = min(bound, Decimal(claim.bound_usd))
    return replace(claim, profile=profile, bound_usd=str(bound), network=network)


__all__ = [
    "CLAIM_KEY",
    "WORKFLOW_STEP_PROFILE",
    "StepClaim",
    "StepClaimRevoked",
    "claim_for_session_id",
    "claim_from_session",
    "live_refusal",
    "merge_constraints",
    "narrow_to_current",
    "refresh_ticket_refusal",
    "request_state",
    "step_budget_usd",
    "step_policy",
    "step_tool_policy",
    "ticket_refusal",
    "ticket_session",
]
