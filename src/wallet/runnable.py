from __future__ import annotations


def agent_runnable(user_id: str, agent_id: str) -> bool:
    from src.repositories import agents_repo

    agent = agents_repo().get_runnable_by_slug(user_id, agent_id)
    return agent is not None and agent.get("deleted_at") is None and agent["id"] == agent_id


def chat_allowed(user_id: str) -> bool:
    from app.auth.access import can_access
    from app.resource_types import ResourceType

    return bool(can_access(user_id, ResourceType.CHAT.value, "chat"))


def can_run_agent(user_id: str, agent_id: str) -> bool:
    return agent_runnable(user_id, agent_id) and chat_allowed(user_id)
