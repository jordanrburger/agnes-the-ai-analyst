from __future__ import annotations

from typing import Any
from uuid import uuid4

from src.personal_agent.audience import audience_decision, refusal_code
from src.personal_agent.settings import setting

HUMAN_SURFACES = frozenset({"web", "slack_dm", "slack_thread", "teams_dm"})
UNATTENDED_RUN_KINDS = ("schedule", "webhook", "delegation", "event", "api")
MESSAGE_SCAN = 200
MAX_PENDING_RULES = 20


class RuleRefused(Exception):
    def __init__(self, code: str, status: int = 403) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _refuse_while_standing_instructions() -> None:
    from src.standing_instructions import settings

    if settings.enabled():
        raise RuleRefused("rules_are_standing_instructions", 409)


def owner_turn(user: dict[str, Any], session_id: str | None) -> dict[str, str]:
    from app.chat.turn_context import read_turn
    from src.repositories import (
        agent_runs_repo,
        chat_message_repo,
        chat_session_repo,
        personal_agents_repo,
    )

    _require_available(user)
    if not session_id:
        raise RuleRefused("rules_need_a_chat_turn")
    user_id = str(user["id"])
    binding = personal_agents_repo().get(user_id)
    if binding is None:
        raise RuleRefused("no_personal_agent", 404)
    agent_id = str(binding["agent_id"])
    session = chat_session_repo().get_session(session_id)
    if (
        session is None
        or str(session.user_email).lower() != str(user.get("email") or "").lower()
        or getattr(session, "is_co_session", False)
        or str(getattr(session, "agent_id", None) or "") != agent_id
    ):
        raise RuleRefused("not_your_personal_agent")
    surface = str(getattr(session.surface, "value", session.surface))
    if surface not in HUMAN_SURFACES or getattr(session, "delegated_from", None):
        raise RuleRefused("human_turn_required")
    if agent_runs_repo().session_ids_for_trigger_kinds([session_id], UNATTENDED_RUN_KINDS):
        raise RuleRefused("human_turn_required")
    turn = read_turn(session_id)
    if (
        turn is None
        or turn.is_open() is not True
        or str(turn.user_id or "") != user_id
        or str(turn.agent_id or "") != agent_id
        or not turn.message_id
    ):
        raise RuleRefused("human_turn_required")
    email = str(user.get("email") or "").lower()
    for message in chat_message_repo().list_recent_messages(session_id, limit=MESSAGE_SCAN):
        if message.id == turn.message_id:
            sender = str(message.sender_email or "").lower()
            if message.role == "user" and sender in ("", email):
                return {"agent_id": agent_id, "turn_id": turn.turn_id, "source_message_id": turn.message_id}
            break
    raise RuleRefused("human_turn_required")


def _require_available(user: dict[str, Any]) -> None:
    eligible, reason = audience_decision(str(user["id"]))
    if not eligible:
        raise RuleRefused(refusal_code(reason), 409)


def _refusal_status(code: str) -> int:
    return 404 if code == "rule_not_found" else 400


def propose_rule(user: dict[str, Any], session_id: str | None, text: str, replaces: str | None) -> dict[str, Any]:
    _refuse_while_standing_instructions()
    from src.repositories import personal_agent_rules_repo
    from src.repositories.personal_agent_rules_pg import RuleRefusal

    turn = owner_turn(user, session_id)
    cleaned = " ".join(str(text or "").split())
    if not cleaned:
        raise RuleRefused("rule_empty", 400)
    try:
        return personal_agent_rules_repo().propose(
            rule_id=f"par_{uuid4().hex}",
            user_id=str(user["id"]),
            text=cleaned,
            source_message_id=turn["source_message_id"],
            replaces=replaces,
            max_chars=int(setting("rules_max_chars")),
            max_pending=MAX_PENDING_RULES,
        )
    except RuleRefusal as exc:
        raise RuleRefused(exc.code, _refusal_status(exc.code)) from exc


def propose_removal(user: dict[str, Any], session_id: str | None, rule_id: str) -> dict[str, Any]:
    _refuse_while_standing_instructions()
    from src.repositories import personal_agent_rules_repo
    from src.repositories.personal_agent_rules_pg import RuleRefusal

    turn = owner_turn(user, session_id)
    try:
        return personal_agent_rules_repo().propose_removal(
            rule_id=f"par_{uuid4().hex}",
            user_id=str(user["id"]),
            target_id=str(rule_id),
            source_message_id=turn["source_message_id"],
            max_pending=MAX_PENDING_RULES,
        )
    except RuleRefusal as exc:
        raise RuleRefused(exc.code, _refusal_status(exc.code)) from exc


def confirm_rule(user: dict[str, Any], rule_id: str) -> dict[str, Any]:
    _refuse_while_standing_instructions()
    from src.repositories import personal_agent_rules_repo
    from src.repositories.personal_agent_rules_pg import RuleRefusal

    _require_available(user)
    try:
        return personal_agent_rules_repo().confirm(str(user["id"]), str(rule_id), int(setting("rules_max_chars")))
    except RuleRefusal as exc:
        raise RuleRefused(exc.code, _refusal_status(exc.code)) from exc


def reject_rule(user: dict[str, Any], rule_id: str) -> None:
    _refuse_while_standing_instructions()
    from src.repositories import personal_agent_rules_repo

    _require_available(user)
    if not personal_agent_rules_repo().reject(str(user["id"]), str(rule_id)):
        raise RuleRefused("rule_not_found", 404)
