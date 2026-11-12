from __future__ import annotations

from typing import Any

from src.human_turn import HumanTurnRefused, verified_human_turn
from src.repositories import agents_repo, use_pg, users_repo


class SteeringRefused(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def steering_owner(repo: Any, chat_id: str, sender_email: str) -> dict[str, Any]:
    if not use_pg():
        raise SteeringRefused("unsupported")
    session = repo.get_session(chat_id)
    user = users_repo().get_by_email_ci(sender_email)
    if (
        session is None
        or user is None
        or user.get("active") is False
        or str(session.user_email).lower() != sender_email.lower()
        or getattr(session, "is_co_session", False)
        or str(getattr(session.surface, "value", session.surface)) != "web"
        or getattr(session, "delegated_from", None)
        or getattr(session, "delegation_depth", 0)
        or getattr(session, "profile", None)
        or getattr(session, "channel_thread_id", None)
        or any(p.left_at is None for p in repo.get_session_participants(chat_id))
    ):
        raise SteeringRefused("human_owner_required")
    agent_id = str(getattr(session, "agent_id", None) or "")
    agent = agents_repo().get_by_id(agent_id) if agent_id else None
    if (
        agent is None
        or agent.get("deleted_at") is not None
        or str(agent.get("owner_user_id")) != str(user["id"])
        or agent.get("status") != "ready"
    ):
        raise SteeringRefused("human_owner_required")
    return user


def steering_supported(manager: Any, repo: Any, chat_id: str, sender_email: str) -> bool:
    if (
        manager is None
        or getattr(manager._config, "harness", "claude-code") != "copilot"
        or getattr(manager._provider, "provides_own_credentials", False) is True
    ):
        return False
    try:
        steering_owner(repo, chat_id, sender_email)
    except SteeringRefused:
        return False
    return True


def require_steering_turn(repo: Any, chat_id: str, sender_email: str, turn_id: str) -> dict[str, Any]:
    user = steering_owner(repo, chat_id, sender_email)
    session = repo.get_session(chat_id)
    try:
        witness = verified_human_turn(user, chat_id, str(session.agent_id), frozenset({"web"}))
    except HumanTurnRefused as exc:
        raise SteeringRefused(exc.code) from exc
    if witness["turn_id"] != turn_id:
        raise SteeringRefused("too_late")
    return user
