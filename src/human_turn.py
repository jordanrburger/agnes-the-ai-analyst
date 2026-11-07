from __future__ import annotations

from typing import Any

HUMAN_CHAT_SURFACES = frozenset({"web", "slack_dm", "slack_thread", "teams_dm"})
UNATTENDED_RUN_KINDS = ("schedule", "webhook", "delegation", "event", "api")
MESSAGE_SCAN = 200


class HumanTurnRefused(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def verified_human_turn(
    user: dict[str, Any], session_id: str, agent_id: str, surfaces: frozenset[str]
) -> dict[str, str]:
    turn, _message = _verified_turn_message(user, session_id, agent_id, surfaces)
    return turn


def verified_human_turn_text(user: dict[str, Any], session_id: str, agent_id: str, surfaces: frozenset[str]) -> str:
    _turn, message = _verified_turn_message(user, session_id, agent_id, surfaces)
    return str(message.content or "")


def _verified_turn_message(
    user: dict[str, Any], session_id: str, agent_id: str, surfaces: frozenset[str]
) -> tuple[dict[str, str], Any]:
    from app.chat.turn_context import read_turn
    from src.repositories import agent_runs_repo, chat_message_repo, chat_session_repo

    user_id = str(user["id"])
    session = chat_session_repo().get_session(session_id)
    if (
        session is None
        or str(session.user_email).lower() != str(user.get("email") or "").lower()
        or getattr(session, "is_co_session", False)
        or str(getattr(session, "agent_id", None) or "") != agent_id
    ):
        raise HumanTurnRefused("not_your_agent")
    surface = str(getattr(session.surface, "value", session.surface))
    if surface not in surfaces or getattr(session, "delegated_from", None):
        raise HumanTurnRefused("human_turn_required")
    if agent_runs_repo().session_ids_for_trigger_kinds([session_id], UNATTENDED_RUN_KINDS):
        raise HumanTurnRefused("human_turn_required")
    turn = read_turn(session_id)
    if (
        turn is None
        or turn.is_open() is not True
        or str(turn.user_id or "") != user_id
        or str(turn.agent_id or "") != agent_id
        or not turn.message_id
    ):
        raise HumanTurnRefused("human_turn_required")
    email = str(user.get("email") or "").lower()
    for message in chat_message_repo().list_recent_messages(session_id, limit=MESSAGE_SCAN):
        if message.id == turn.message_id:
            sender = str(message.sender_email or "").lower()
            if message.role == "user" and sender in ("", email):
                return {"agent_id": agent_id, "turn_id": turn.turn_id, "source_message_id": turn.message_id}, message
            break
    raise HumanTurnRefused("human_turn_required")
