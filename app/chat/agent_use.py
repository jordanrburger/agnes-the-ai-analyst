from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager

from app.chat.manager import SessionRuntimeUnavailable

logger = logging.getLogger(__name__)

_MESSAGES = {
    "deleted": "This agent was deleted.",
    "deleting": "This agent is being deleted; try again in a moment.",
}


class AgentUnavailable(SessionRuntimeUnavailable):
    def __init__(self, agent_id: str, reason: str) -> None:
        self.agent_id = agent_id
        self.reason = reason
        self.code = f"agent_{reason}"
        super().__init__(_MESSAGES[reason])


@contextmanager
def using_agent(agent_id: str) -> Iterator[None]:
    from src.repositories import agent_settings_changes_repo, agents_repo, use_pg
    from src.repositories.agent_settings_changes_pg import AgentFencePoolExhausted, AgentLockBusy

    if not use_pg():
        yield
        return
    with ExitStack() as stack:
        try:
            stack.enter_context(agent_settings_changes_repo().agent_use_fence(agent_id, exclusive=False))
        except AgentFencePoolExhausted:
            logger.warning("agent use fence: no lock connection free for agent %s; proceeding unfenced", agent_id)
        except AgentLockBusy as exc:
            raise AgentUnavailable(agent_id, "deleting") from exc
        agent = agents_repo().get_by_id(agent_id, include_managed=True)
        if agent is not None and agent.get("deleted_at") is not None:
            raise AgentUnavailable(agent_id, "deleted")
        yield
