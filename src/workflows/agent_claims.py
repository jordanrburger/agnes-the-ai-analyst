from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from src.agent_action_policy import WORKFLOW_STEP_PROFILE, is_workflow_step_session

logger = logging.getLogger(__name__)

CLAIM_KEY = "workflow_step"
LIVE_RUN_STATES = ("running", "waiting_for_approval")
RELAY_SCOPES = ("main", "mcp")

CLAIM_INVALID = "workflow_step_claim_invalid"
CLAIM_UNAVAILABLE = "workflow_step_claim_unavailable"
CLAIM_ENDED = "workflow_step_ended"
CLAIM_CANCELLED = "workflow_step_cancelled"
CLAIM_PAUSED = "workflow_step_paused"
CLAIM_EPOCH = "workflow_step_authority_changed"
CLAIM_SCOPE = "workflow_step_scope_forbidden"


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
            )
        except (KeyError, TypeError, ValueError):
            return None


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
    from src.repositories import chat_session_repo

    return chat_session_repo().get_session(session_id)


def claim_for_session_id(session_id: str | None) -> StepClaim | None:
    return claim_from_session(session_of(session_id))


def live_refusal(
    claim: StepClaim, state_reader: Callable[[str, str], dict[str, Any] | None] | None = None
) -> str | None:
    try:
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
    if state["run_state"] not in LIVE_RUN_STATES or state["root_state"] not in LIVE_RUN_STATES:
        return CLAIM_ENDED
    if state["workflow_paused"] is not None:
        return CLAIM_PAUSED
    if int(state["run_epoch"]) != claim.authority_epoch or int(state["workflow_epoch"]) != claim.authority_epoch:
        return CLAIM_EPOCH
    if state["step_state"] != "running" or state["step_finished"] is not None:
        return CLAIM_ENDED
    if state["open_attempt"] is None or int(state["open_attempt"]) != claim.attempt:
        return CLAIM_ENDED
    return None


def ticket_refusal(row: Mapping[str, Any]) -> str | None:
    session_id = row.get("session_id")
    try:
        session = session_of(session_id)
    except Exception:
        logger.warning("workflow step: session %s could not be read", session_id, exc_info=True)
        return CLAIM_UNAVAILABLE
    if session is None or not is_workflow_step_session(session):
        return None
    try:
        claim = claim_from_session(session)
    except StepClaimRevoked as exc:
        return exc.code
    assert claim is not None
    if row.get("scope") not in RELAY_SCOPES:
        return CLAIM_SCOPE
    return live_refusal(claim)


def step_tool_policy(session_id: str | None) -> dict[str, dict[str, Any]] | None:
    claim = claim_for_session_id(session_id)
    if claim is None:
        return None
    refusal = live_refusal(claim)
    if refusal is not None:
        raise StepClaimRevoked(refusal)
    return {tool_id: {} for tool_id in claim.tool_ids}


def step_budget_usd(session_id: str | None) -> float | None:
    claim = claim_for_session_id(session_id)
    if claim is None or claim.bound_usd is None:
        return None
    return float(claim.bound_usd)


__all__ = [
    "CLAIM_KEY",
    "WORKFLOW_STEP_PROFILE",
    "StepClaim",
    "StepClaimRevoked",
    "claim_for_session_id",
    "claim_from_session",
    "live_refusal",
    "step_budget_usd",
    "step_tool_policy",
    "ticket_refusal",
]
