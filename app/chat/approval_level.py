from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

SWITCH = "approval_levels"
LIMIT_SWITCH = "approval_level_limit"
ASK = "ask"
EXCEPT_CRITICAL = "except_critical"
EVERYTHING = "everything"
LEVELS = (ASK, EXCEPT_CRITICAL, EVERYTHING)
EVERYONE_GROUP = "Everyone"
COMMAND_DISPLAY_LIMIT = 1990
FILE_SCAN_LIMIT = 256_000
FIRST_PARTY_SERVERS = frozenset({"agnes", "agnes-foundation", "host"})

_CRITICAL_TOOLS = frozenset(
    {"agent_delete", "delete_agent", "agents_delete", "ExitPlanMode", "data_app_agent_access_set"}
)
_OUTBOUND_MAIL_TOOLS = frozenset({"send_message", "forward", "reply", "create_filter"})
_PASSWORD_TOOL = "artifact_password"
_FILE_TOOLS = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})
_SHARING_TEXT = re.compile(r"share|sharing|visibility|everyone|\bpublic\b|--group|--audience|--access", re.IGNORECASE)
_SENSITIVE_TEXT = re.compile(
    r"share|sharing|visibility|everyone|\bpublic\b|--group|--audience|--access"
    r"|-X\s*DELETE|--request[=\s]+DELETE|/api/(v1/)?agents/|agent-access",
    re.IGNORECASE,
)
_INDIRECTION = re.compile(
    r"\$|`|\beval\b|\b(ba|z|da)?sh\s+-c\b|\bbase64\b|\bxxd\b|\b(python3?|perl|node|ruby)\s+-[ce]\b",
    re.IGNORECASE,
)
_SEGMENT_BREAK = re.compile(r"[\n|;&]")
_AGNES_WORD = re.compile(r"\bagnes\b", re.IGNORECASE)
_AGENT_WORD = re.compile(r"\bagents?\b", re.IGNORECASE)
_DELETE_WORD = re.compile(r"\b(delete|rm|remove)\b", re.IGNORECASE)
_PASSWORD_WORD = re.compile(r"\bpassword\b", re.IGNORECASE)
_CLEAR_FLAG = re.compile(r"--clear\b", re.IGNORECASE)
_QUOTING = re.compile(r"[\\'\"]")
_REACHES_AGNES = re.compile(r"\bagnes\b|\bcurl\b|\bwget\b|https?://", re.IGNORECASE)
_SHARE_TOOL = re.compile(r"share|visibility|audience", re.IGNORECASE)
_AUDIENCE_KEY = re.compile(r"group|audience|sharing|share|everyone|access|recipient", re.IGNORECASE)
_NARROW_SHARE_TOOLS = frozenset(
    {
        "artifact_share",
        "artifact_unshare",
        "artifact_share_check",
        "artifact_share_get",
        "data_app_share",
        "data_app_share_get",
    }
)


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def instance_limit() -> str:
    from app.switches import switch_value

    value = switch_value(LIMIT_SWITCH)
    return value if value in LEVELS else EXCEPT_CRITICAL


def within_limit(level: str | None) -> bool:
    return level in LEVELS and _rank(level) <= _rank(instance_limit())


def capped(level: str | None) -> str:
    if level not in LEVELS:
        return ASK
    return LEVELS[min(_rank(level), _rank(instance_limit()))]


def bare_name(tool: Any) -> str:
    if not isinstance(tool, str):
        return ""
    name = tool.split("__", 2)[2] if tool.startswith("mcp__") and tool.count("__") >= 2 else tool
    return name.rsplit(".", 1)[-1]


def first_party_name(tool: Any) -> str | None:
    if not isinstance(tool, str) or not tool.startswith("mcp__"):
        return None
    parts = tool.split("__", 2)
    if len(parts) != 3 or parts[1] not in FIRST_PARTY_SERVERS or "." in parts[2] or not parts[2]:
        return None
    from app.api.mcp.tools_generator import passthrough_catalog

    return None if parts[2] in passthrough_catalog().serveable else parts[2]


def _everyone_names() -> set[str]:
    from src.grant_scopes import EVERYONE_TARGET_LABEL
    from src.repositories import user_groups_repo

    names = {EVERYONE_GROUP.casefold(), EVERYONE_TARGET_LABEL.casefold(), "everyone"}
    group = user_groups_repo().get_by_name(EVERYONE_GROUP)
    if group and group.get("id"):
        names.add(str(group["id"]).casefold())
    return names


def is_everyone_target(ref: Any) -> bool:
    return isinstance(ref, str) and ref.strip().casefold() in _everyone_names()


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


def _reaches_everyone(name: str, args: dict, everyone: set[str]) -> bool:
    if any(_truthy(v) for k, v in args.items() if str(k).casefold() == "everyone"):
        return True
    visibility = args.get("visibility")
    if isinstance(visibility, str) and visibility.strip().casefold() == "public":
        return True
    if (
        name in ("artifact_create", "artifact_create_from_file")
        and (visibility is None or (isinstance(visibility, str) and not visibility.strip()))
        and _default_visibility() == "public"
    ):
        return True
    audience = [v for k, v in args.items() if _AUDIENCE_KEY.search(str(k)) for v in _strings(v)]
    return any(v.strip().casefold() in everyone for v in audience)


def _default_visibility() -> str:
    from app.instance_config import artifacts_config

    return str(artifacts_config()["default_visibility"])


def _normalized(text: str) -> str:
    return _QUOTING.sub("", text)


def _deletes_agent(text: str) -> bool:
    return any(
        _AGNES_WORD.search(part) and _AGENT_WORD.search(part) and _DELETE_WORD.search(part)
        for part in _SEGMENT_BREAK.split(text)
    )


def _clears_password(text: str) -> bool:
    return any(_PASSWORD_WORD.search(part) and _CLEAR_FLAG.search(part) for part in _SEGMENT_BREAK.split(text))


def _mentions_critical(text: str) -> bool:
    flat = _normalized(text)
    if _SENSITIVE_TEXT.search(text) or _SENSITIVE_TEXT.search(flat) or _deletes_agent(flat) or _clears_password(flat):
        return True
    return bool(_INDIRECTION.search(text) and _REACHES_AGNES.search(flat))


def _text_is_critical(text: str) -> bool:
    return len(text) >= COMMAND_DISPLAY_LIMIT or _mentions_critical(text)


def _file_text(args: dict) -> str:
    keys = ("content", "new_string", "new_source", "edits")
    return "\n".join(v for key in keys for v in _strings(args.get(key)))


def _sends_mail(name: str) -> bool:
    if name in _OUTBOUND_MAIL_TOOLS:
        return True
    return "gmail" in name.lower() and any(name.endswith(f"_{tool}") for tool in _OUTBOUND_MAIL_TOOLS)


def _dotted_names(tool: Any) -> list[str]:
    from app.chat.tool_approvals import AGNES_MCP_SERVER, agnes_passthrough_matches

    prefix = f"mcp__{AGNES_MCP_SERVER}__"
    if not isinstance(tool, str) or not tool.startswith(prefix) or "." in tool:
        return []
    matches = agnes_passthrough_matches(tool[len(prefix) :])
    return [f"{prefix}{t['source_name']}.{t['exposed_name']}" for t in matches.values()]


def is_critical(tool: Any, arguments: dict | None, command: Any = None) -> bool:
    dotted = _dotted_names(tool)
    if dotted:
        return any(is_critical(name, arguments, command) for name in dotted)
    name = bare_name(tool)
    args = arguments if isinstance(arguments, dict) else None
    if name in _CRITICAL_TOOLS or _sends_mail(name):
        return True
    if name == _PASSWORD_TOOL:
        return args is None or _truthy(args.get("clear"))
    if tool == "Bash":
        text = args.get("command") if args and isinstance(args.get("command"), str) else command
        return not isinstance(text, str) or _text_is_critical(text)
    if tool in _FILE_TOOLS:
        text = _file_text(args) if args is not None else None
        return text is None or len(text) > FILE_SCAN_LIMIT or _mentions_critical(text)
    sharing = bool(_SHARE_TOOL.search(name))
    if args is None:
        return sharing
    try:
        return _reaches_everyone(name, args, _everyone_names()) or (
            sharing and first_party_name(tool) not in _NARROW_SHARE_TOOLS
        )
    except Exception:
        logger.debug("approval level: classification lookup failed; treating the call as critical", exc_info=True)
        return True


def _mentions_sharing(text: Any) -> bool:
    return isinstance(text, str) and bool(_SHARING_TEXT.search(text) or _SHARING_TEXT.search(_normalized(text)))


def opens_sharing(tool: Any, arguments: dict | None, command: Any = None) -> bool:
    dotted = _dotted_names(tool)
    if dotted:
        return any(opens_sharing(name, arguments, command) for name in dotted)
    args = arguments if isinstance(arguments, dict) else {}
    if bare_name(tool) in _CRITICAL_TOOLS:
        return False
    if tool == "Bash":
        return _mentions_sharing(args.get("command") if isinstance(args.get("command"), str) else command)
    if tool in _FILE_TOOLS:
        return _mentions_sharing(_file_text(args))
    name = bare_name(tool)
    return bool(_SHARE_TOOL.search(name)) or _reaches_everyone(name, args, _everyone_names())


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


def _always(_arguments: dict) -> bool:
    return True


def _personal_note(arguments: dict) -> bool:
    scope = arguments.get("scope")
    return scope is None or scope == "personal"


NOTIFICATION_DECIDABLE: dict[str, tuple[str, Callable[[dict], bool]]] = {
    "artifact_follow_add": ("Follow an artifact", _always),
    "artifact_follow_remove": ("Stop following an artifact", _always),
    "data_app_create_draft": ("Create a data app draft", _always),
    "monitoring_follow": ("Follow a monitored indicator", _always),
    "monitoring_snooze": ("Snooze a monitoring finding", _always),
    "notification_mark_read": ("Mark a notification as read", _always),
    "notification_mark_unread": ("Mark a notification as unread", _always),
    "remember": ("Remember a note", _personal_note),
}


def decidable_from_notification(frame: Any) -> bool:
    try:
        if not isinstance(frame, dict) or frame.get("type") != "approval_request":
            return False
        tool = frame.get("tool")
        if not isinstance(tool, str) or not tool.strip() or frame.get("plan") or frame.get("always_asks"):
            return False
        name = first_party_name(tool)
        entry = NOTIFICATION_DECIDABLE.get(name) if name else None
        if entry is None:
            return False
        command = frame.get("command")
        arguments = frame_arguments(frame)
        if arguments is None or not entry[1](arguments):
            return False
        return not is_critical(tool, arguments, command) and not opens_sharing(tool, arguments, command)
    except Exception:
        logger.warning("approval level: notification classification failed; asking in the app", exc_info=True)
        return False


_OWNER_CHECKED_TOOLS = frozenset({"Bash", *_FILE_TOOLS, "apply_patch"})


def _declared_read_only(name: str) -> bool:
    from src.mcp_tooling import TOOL_ANNOTATIONS

    annotations = TOOL_ANNOTATIONS.get(name)
    return bool(annotations and annotations.get("readOnlyHint") is True)


def owner_check(frame: Any) -> bool:
    try:
        if not isinstance(frame, dict) or frame.get("type") != "approval_request":
            return True
        tool = frame.get("tool")
        if not isinstance(tool, str) or not tool.strip():
            return True
        if tool in _OWNER_CHECKED_TOOLS or bare_name(tool) in _OWNER_CHECKED_TOOLS:
            return True
        name = first_party_name(tool)
        if name is None:
            return True
        command = frame.get("command")
        arguments = frame_arguments(frame)
        if is_critical(tool, arguments, command) or opens_sharing(tool, arguments, command):
            return True
        if decidable_from_notification(frame):
            return False
        return not _declared_read_only(name)
    except Exception:
        logger.warning("approval level: owner-check classification failed; asking for the owner", exc_info=True)
        return True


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
    return capped(level)


def level_chosen(user_email: str | None, agent_id: str | None) -> bool:
    try:
        user_id = _user_id(user_email)
        if user_id is None:
            return False
        from src.repositories import user_preferences_repo

        return user_preferences_repo().chosen_approval_level(user_id, agent_id) is not None
    except Exception:
        logger.debug("approval level: chosen level lookup failed", exc_info=True)
        return False


def raises(before: str | None, after: str | None) -> bool:
    return _rank(after) > _rank(before)


def _rank(level: str | None) -> int:
    return LEVELS.index(level) if level in LEVELS else 0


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
    "COMMAND_DISPLAY_LIMIT",
    "EVERYONE_GROUP",
    "EVERYTHING",
    "EXCEPT_CRITICAL",
    "FILE_SCAN_LIMIT",
    "FIRST_PARTY_SERVERS",
    "LEVELS",
    "LIMIT_SWITCH",
    "NOTIFICATION_DECIDABLE",
    "SWITCH",
    "bare_name",
    "capped",
    "decidable_from_notification",
    "owner_check",
    "effective_level",
    "enabled",
    "first_party_name",
    "frame_arguments",
    "instance_limit",
    "is_critical",
    "is_everyone_target",
    "is_human_turn",
    "level_chosen",
    "raises",
    "opens_sharing",
    "owns_agent",
    "skips_card",
    "within_limit",
]
