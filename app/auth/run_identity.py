from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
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


OWNER_DEACTIVATED = "agent_owner_deactivated"
AGENT_PAUSED = "agent_paused"
TASK_YIELDED = "task_yielded"
RUN_REFUSAL_HEADER = "x-agnes-run-refusal"


def agent_is_paused(agent_id: Any) -> bool:
    if not agent_id:
        return False
    from src.repositories import agent_pauses_repo, use_pg

    if not use_pg():
        return False
    return bool(agent_pauses_repo().is_paused(str(agent_id)))


def session_run_is_yielded(session_id: Any) -> bool:
    if not session_id:
        return False
    from src.repositories import agent_tasks_repo, use_pg

    if not use_pg():
        return False
    return bool(agent_tasks_repo().session_run_yielded(str(session_id)))


@contextmanager
def dispatch_guard(agent_id: Any) -> Iterator[bool]:
    from src.repositories import agent_pauses_repo, use_pg

    if not agent_id or not use_pg():
        yield False
        return
    with agent_pauses_repo().dispatch_guard(str(agent_id)) as paused:
        yield bool(paused)


def session_agent_is_paused(session_id: Any) -> bool:
    if not session_id:
        return False
    from src.repositories import chat_session_repo, use_pg

    if not use_pg():
        return False
    session = chat_session_repo().get_session(str(session_id))
    return agent_is_paused(getattr(session, "agent_id", None)) if session is not None else False


def agent_run_block(agent: dict[str, Any] | None, caller_id: Any = None) -> str | None:
    if not agent:
        return None
    owner_id = str(agent.get("owner_user_id") or "")
    if not owner_id:
        return None
    from src.repositories import users_repo

    owner = users_repo().get_by_id(owner_id)
    if owner is None:
        if caller_id is not None and str(caller_id) != owner_id:
            return OWNER_DEACTIVATED
    elif not bool(owner.get("active", True)):
        return OWNER_DEACTIVATED
    if agent_is_paused(agent.get("id")):
        return AGENT_PAUSED
    return None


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
