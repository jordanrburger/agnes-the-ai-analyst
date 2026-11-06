from __future__ import annotations

import json
import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

SWITCH = "approval_levels"
ASK = "ask"
EXCEPT_CRITICAL = "except_critical"
EVERYTHING = "everything"
LEVELS = (ASK, EXCEPT_CRITICAL, EVERYTHING)
EVERYONE_GROUP = "Everyone"

_CRITICAL_TOOLS = frozenset({"agent_delete", "delete_agent", "agents_delete"})
_DELETE_AGENT_COMMAND = re.compile(
    r"\bagnes\s+agents?\s+(delete|rm|remove)\b"
    r"|-X\s*DELETE\b[^|;&]*/api/(v1/)?agents/"
    r"|/api/(v1/)?agents/[^\s'\"]+['\"]?\s+[^|;&]*-X\s*DELETE\b",
    re.IGNORECASE,
)
_SHARE_EVERYONE_COMMAND = re.compile(r"--everyone\b|--visibility[=\s]+['\"]?public\b", re.IGNORECASE)


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def bare_name(tool: Any) -> str:
    if not isinstance(tool, str):
        return ""
    name = tool.split("__", 2)[2] if tool.startswith("mcp__") and tool.count("__") >= 2 else tool
    return name.rsplit(".", 1)[-1]


def _is_everyone_group(ref: Any) -> bool:
    if not isinstance(ref, str) or not ref.strip():
        return False
    if ref.strip().casefold() == EVERYONE_GROUP.casefold():
        return True
    try:
        from src.repositories import user_groups_repo

        group = user_groups_repo().get_by_name(EVERYONE_GROUP)
    except Exception:
        logger.debug("approval level: Everyone group lookup failed; treating the share as critical", exc_info=True)
        return True
    return bool(group) and str(group.get("id")) == ref.strip()


def is_critical(tool: Any, arguments: dict | None, command: Any = None) -> bool:
    name = bare_name(tool)
    args = arguments if isinstance(arguments, dict) else {}
    if name in _CRITICAL_TOOLS or name == "ExitPlanMode":
        return True
    if name == "Bash":
        text = args.get("command") if isinstance(args.get("command"), str) else command
        text = text if isinstance(text, str) else ""
        return bool(_DELETE_AGENT_COMMAND.search(text) or _SHARE_EVERYONE_COMMAND.search(text))
    if args.get("everyone") is True or args.get("visibility") == "public":
        return True
    return name == "artifact_share" and _is_everyone_group(args.get("group_id"))


_CALL_SHAPE = re.compile(r"\A[\w.\-]+\((?P<args>\{.*\})\)\Z", re.DOTALL)


def frame_arguments(frame: dict) -> dict | None:
    from app.chat.approval_preview import arguments_of

    arguments = arguments_of(frame)
    if arguments is not None:
        return arguments
    command = frame.get("command")
    match = _CALL_SHAPE.match(command.strip()) if isinstance(command, str) else None
    if match is None:
        return None
    try:
        parsed = json.loads(match.group("args"))
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _user_id(user_email: str | None) -> str | None:
    if not user_email:
        return None
    from src.repositories import users_repo

    row = users_repo().get_by_email(user_email)
    return str(row["id"]) if row else None


def effective_level(user_email: str | None, agent_id: str | None) -> str:
    try:
        user_id = _user_id(user_email)
        if user_id is None:
            return ASK
        from src.repositories import user_preferences_repo

        level = user_preferences_repo().effective_approval_level(user_id, agent_id)
    except Exception as exc:
        from src.repositories import RequiresPostgresBackend

        if not isinstance(exc, RequiresPostgresBackend):
            logger.warning("approval level lookup failed for %s; asking", user_email, exc_info=True)
        return ASK
    return level if level in LEVELS else ASK


def is_human_turn(user_email: str | None, session_id: str, agent_id: str | None) -> bool:
    from src.human_turn import HUMAN_CHAT_SURFACES, HumanTurnRefused, verified_human_turn
    from src.repositories import users_repo

    try:
        user = users_repo().get_by_email(user_email) if user_email else None
        if user is None:
            return False
        verified_human_turn(dict(user), session_id, agent_id or "", HUMAN_CHAT_SURFACES)
    except HumanTurnRefused:
        return False
    except Exception:
        logger.debug("approval level: human turn check failed", exc_info=True)
        return False
    return True


def owns_agent(user_email: str | None, agent_id: str | None) -> bool:
    if not agent_id:
        return False
    try:
        user_id = _user_id(user_email)
        from src.repositories import agents_repo

        row = agents_repo().get_by_id(agent_id)
    except Exception:
        logger.debug("approval level: agent owner lookup failed", exc_info=True)
        return False
    return bool(row and user_id and row.get("owner_user_id") == user_id)


def skips_card(level: str, *, human_turn: bool) -> bool:
    return level == EVERYTHING or (level == EXCEPT_CRITICAL and human_turn)


__all__ = [
    "ASK",
    "EVERYONE_GROUP",
    "EVERYTHING",
    "EXCEPT_CRITICAL",
    "LEVELS",
    "SWITCH",
    "bare_name",
    "effective_level",
    "enabled",
    "frame_arguments",
    "is_critical",
    "is_human_turn",
    "owns_agent",
    "skips_card",
]
