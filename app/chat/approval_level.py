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
_SHARE_EVERYONE_COMMAND = re.compile(
    r"--everyone\b|--visibility[=\s]+['\"]?public\b|--(group|groups|audience|access)[=\s]+['\"]?everyone\b",
    re.IGNORECASE,
)
_SHARE_COMMAND = re.compile(r"\bshare\b|--group|--visibility|--audience|--access", re.IGNORECASE)
_SHARE_TOOL = re.compile(r"share|visibility|audience", re.IGNORECASE)
_AUDIENCE_KEY = re.compile(r"group|audience|sharing|share|everyone|access", re.IGNORECASE)
_NARROW_SHARE_TOOLS = frozenset(
    {
        "artifact_share",
        "artifact_unshare",
        "artifact_share_get",
        "data_app_share",
        "data_app_share_get",
    }
)


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def bare_name(tool: Any) -> str:
    if not isinstance(tool, str):
        return ""
    name = tool.split("__", 2)[2] if tool.startswith("mcp__") and tool.count("__") >= 2 else tool
    return name.rsplit(".", 1)[-1]


def _everyone_group_id() -> str | None:
    from src.repositories import user_groups_repo

    group = user_groups_repo().get_by_name(EVERYONE_GROUP)
    return str(group["id"]) if group and group.get("id") else None


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().casefold() in ("true", "1", "yes", "on")
    return value is True or (isinstance(value, int) and not isinstance(value, bool) and value != 0)


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list | tuple | set):
        return [item for v in value for item in _strings(v)]
    if isinstance(value, dict):
        return [item for v in value.values() for item in _strings(v)]
    return []


def _names_everyone(values: list[str], everyone_id: str | None) -> bool:
    return any(
        v.strip().casefold() == EVERYONE_GROUP.casefold() or (everyone_id is not None and v.strip() == everyone_id)
        for v in values
    )


def _audience_values(args: dict) -> list[str]:
    return [v for key, value in args.items() if _AUDIENCE_KEY.search(str(key)) for v in _strings(value)]


def _reaches_everyone(args: dict, everyone_id: str | None) -> bool:
    if any(_truthy(v) for k, v in args.items() if str(k).casefold() == "everyone"):
        return True
    if any(str(v).strip().casefold() == "public" for k, v in args.items() if str(k).casefold() == "visibility"):
        return True
    return _names_everyone(_audience_values(args), everyone_id)


def _command_reaches_everyone(text: str, everyone_id: str | None) -> bool:
    if _SHARE_EVERYONE_COMMAND.search(text):
        return True
    return bool(everyone_id and _SHARE_COMMAND.search(text) and everyone_id in text)


def is_critical(tool: Any, arguments: dict | None, command: Any = None) -> bool:
    name = bare_name(tool)
    if name in _CRITICAL_TOOLS or name == "ExitPlanMode":
        return True
    if name == "Bash":
        args = arguments if isinstance(arguments, dict) else {}
        text = args.get("command") if isinstance(args.get("command"), str) else command
        return _command_is_critical(text if isinstance(text, str) else "")
    sharing = bool(_SHARE_TOOL.search(name))
    if not isinstance(arguments, dict):
        return sharing
    try:
        everyone_id = _everyone_group_id()
    except Exception:
        logger.debug("approval level: Everyone group lookup failed; sharing counts as critical", exc_info=True)
        return sharing or bool(_audience_values(arguments)) or _reaches_everyone(arguments, None)
    if _reaches_everyone(arguments, everyone_id):
        return True
    return sharing and name not in _NARROW_SHARE_TOOLS


def _command_is_critical(text: str) -> bool:
    if _DELETE_AGENT_COMMAND.search(text):
        return True
    try:
        everyone_id = _everyone_group_id()
    except Exception:
        logger.debug("approval level: Everyone group lookup failed; sharing counts as critical", exc_info=True)
        return bool(_SHARE_COMMAND.search(text) or _SHARE_EVERYONE_COMMAND.search(text))
    return _command_reaches_everyone(text, everyone_id)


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
