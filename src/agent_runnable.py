from __future__ import annotations

from app.resource_types import ResourceType
from src.request_memo import memoized


def granted_agent_ids(user_id: str) -> set[str]:
    from src.repositories import resource_grants_repo

    return memoized(
        ("granted_agent_ids", user_id),
        lambda: set(resource_grants_repo().list_resource_ids_for_user(user_id, ResourceType.AGENT.value)),
    )


def runnable_agent_ids(user_id: str, agents: dict[str, dict | None]) -> set[str]:
    granted = granted_agent_ids(user_id)
    return {
        agent_id
        for agent_id, agent in agents.items()
        if agent is not None
        and agent.get("deleted_at") is None
        and (agent.get("owner_user_id") == user_id or agent_id in granted)
    }
