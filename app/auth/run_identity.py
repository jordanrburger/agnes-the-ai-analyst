from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.auth.admin_gate import run_with_gate_state

KAI_ENGINE = "kai_engine"
DOCKER_BROKER = "docker_broker"
NATIVE_FOUNDATION = "native_foundation"

_GATE_CLOSED_BY_TRANSPORT = {
    KAI_ENGINE: False,
    DOCKER_BROKER: True,
    NATIVE_FOUNDATION: True,
}


def agent_owner_paused(agent: dict[str, Any] | None) -> bool:
    """True when the agent's owner is deactivated. A shared agent answers
    on its owner's access, so while the owner is deactivated the agent is
    paused for everyone: no new run starts until an admin reassigns or
    removes it. Every surface says "paused"; this is what makes it true at
    the doors a run comes in through, not only for its tool calls."""
    if not agent:
        return False
    owner_id = str(agent.get("owner_user_id") or "")
    if not owner_id:
        return False
    from src.repositories import users_repo

    owner = users_repo().get_by_id(owner_id)
    # A missing owner fails every tool call too (`diagnostic_authority`).
    return owner is None or not bool(owner.get("active", True))


class AgentRunIdentityError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class RunShape:
    agent_session: bool
    admin_gate_closed: bool


def run_shape(agent: dict[str, Any] | None, user_id: str | None, transport: str) -> RunShape:
    admin_gate_closed = _GATE_CLOSED_BY_TRANSPORT[transport]
    if agent is None:
        return RunShape(agent_session=False, admin_gate_closed=admin_gate_closed)
    from src.agent_scope_intersection import agent_is_passthrough

    agent_session = not agent_is_passthrough(agent) or str(user_id) != str(agent.get("owner_user_id"))
    return RunShape(agent_session=agent_session, admin_gate_closed=admin_gate_closed)


def diagnostic_authority(agent: dict[str, Any], user_id: str, shape: RunShape) -> Any:
    from app.api.mcp_policy import agent_call_authority, agent_principal_authority
    from src.repositories import users_repo

    agent_id = str(agent["id"])
    owner_id = str(agent.get("owner_user_id") or "")
    owner = users_repo().get_by_id(owner_id) if owner_id else None
    if owner is None:
        raise AgentRunIdentityError("agent_not_found")
    if not bool(owner.get("active", True)):
        raise AgentRunIdentityError("agent_owner_deactivated")

    def compute() -> Any:
        if shape.agent_session:
            return agent_principal_authority(agent_id, owner_id, str(user_id))
        return agent_call_authority(str(user_id), agent_id)

    closed_subject = (owner_id if shape.agent_session else str(user_id)) if shape.admin_gate_closed else None
    return run_with_gate_state(closed_subject, compute)
