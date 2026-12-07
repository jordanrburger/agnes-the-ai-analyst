from __future__ import annotations

import hashlib
import json
import logging
from typing import Any

from app.coordination.base import CoordinationUnavailable
from app.coordination.factory import coordination
from app.services.slack_mcp import is_slack_source
from src.mcp_catalog import normalize_endpoint

logger = logging.getLogger(__name__)
_MESSAGE_FIELDS = frozenset({"channel_id", "message", "thread_ts", "reply_broadcast"})
_ARGUMENTS_WITHOUT_SCHEMA = {
    "slack_send_message": _MESSAGE_FIELDS | {"draft_id", "unfurl_app_links"},
    "slack_schedule_message": _MESSAGE_FIELDS | {"file_ids", "post_at"},
}
SLACK_POST_TOOLS = frozenset(_ARGUMENTS_WITHOUT_SCHEMA)
_REFUSAL = "Sending a Slack message needs a fresh approval in {brand} chat for its exact destination and text."
PREVIEW_REFUSAL = "Shorten the Slack message so the whole destination and text can fit on the approval card."
LOOKUP_REFUSAL = "The Slack approval could not be checked. Try the request again."
PERMIT_TTL_SECONDS = 60


class InvalidPostArguments(ValueError):
    pass


def post_arguments(tool: dict[str, Any], arguments: dict[str, Any]) -> dict[str, Any]:
    schema = tool.get("input_schema")
    properties = schema.get("properties") if isinstance(schema, dict) else None
    allowed = properties if isinstance(properties, dict) else _ARGUMENTS_WITHOUT_SCHEMA[tool["original_name"]]
    if any(name not in allowed for name in arguments):
        raise InvalidPostArguments("The Slack message contains arguments outside the tool's input schema.")
    actual = {name: value for name, value in arguments.items() if value is not None}
    required = (schema.get("required") or ()) if isinstance(schema, dict) else ()
    if any(name not in actual for name in required):
        raise InvalidPostArguments("The Slack message is missing a required argument.")
    if not all(isinstance(actual.get(key), str) and actual[key].strip() for key in ("channel_id", "message")):
        raise InvalidPostArguments("Provide the Slack destination and message text on the approval card.")
    return actual


def is_slack_post(source: dict[str, Any], tool: dict[str, Any]) -> bool:
    return tool.get("original_name") in SLACK_POST_TOOLS and is_slack_source(source)


def has_personal_post_credential(source: dict[str, Any]) -> bool:
    return (source.get("scope") or "").lower() == "per_user" and (source.get("auth_method") or "").lower() in (
        "oauth",
        "bearer",
    )


def _digest(source: dict[str, Any], tool: dict[str, Any], arguments: dict[str, Any]) -> str:
    content = [
        source["id"],
        normalize_endpoint(source.get("url")),
        source.get("auth_method"),
        tool["tool_id"],
        tool["original_name"],
        arguments,
    ]
    return hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode("ascii")).hexdigest()


def _agnes_slack_posts(rest: str) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    from app.chat.tool_approvals import stdio_tool_name, agnes_passthrough_names
    from src.repositories import mcp_sources_repo, tool_registry_repo
    from src.repositories.tool_registry import PASSTHROUGH

    if stdio_tool_name(rest):
        return []
    return [
        (source, row)
        for source in mcp_sources_repo().list_all(enabled_only=True)
        if is_slack_source(source)
        for row in tool_registry_repo().list_for_source(source["id"])
        if row["mode"] == PASSTHROUGH
        and row.get("enabled", True)
        and rest in agnes_passthrough_names(source.get("name") or "", row["exposed_name"])
        and is_slack_post(source, row)
    ]


def frame_digest(frame: dict[str, Any]) -> str | None:
    from app.api.mcp.foundation_tools import is_reserved_tool_name
    from app.api.mcp.tools_generator import passthrough_catalog
    from app.chat.approval_level import frame_arguments

    name = frame.get("tool")
    if not isinstance(name, str):
        return None
    parts = name.split("__", 2)
    if len(parts) != 3 or parts[0] != "mcp":
        return None
    _, server, exposed = parts
    if server in ("host", "agnes-foundation") and not is_reserved_tool_name(exposed):
        catalog = passthrough_catalog()
        tool = catalog.serveable.get(exposed)
        source = catalog.sources.get(tool["source_id"]) if tool else None
        if tool is None or source is None or not is_slack_post(source, tool):
            return None
    elif server == "agnes":
        posts = _agnes_slack_posts(exposed)
        if not posts:
            return None
        if len(posts) > 1:
            return ""
        ((source, tool),) = posts
    else:
        return None
    if not has_personal_post_credential(source):
        from app.api.mcp_policy import SlackPostPersonalSignInRequired

        raise InvalidPostArguments(str(SlackPostPersonalSignInRequired()))
    arguments = frame_arguments(frame)
    if not arguments or frame.get("command_cut") or not frame.get("command"):
        return ""
    return _digest(source, tool, post_arguments(tool, arguments))


def _key(session_id: str, turn_id: str, user_id: str, approval_digest: str) -> str:
    return f"chat:slack_post_ok:{session_id}:{turn_id}:{user_id}:{approval_digest}"


def grant(session_id: str, turn_id: str, email: str, approval_digest: str) -> str | None:
    from src.repositories import users_repo

    try:
        user = users_repo().get_by_email(email)
        if user is None:
            return None
        key = _key(session_id, turn_id, str(user["id"]), approval_digest)
        coordination().permit_add(key, ttl_s=PERMIT_TTL_SECONDS)
    except Exception:
        logger.warning("Slack post approval could not be recorded for session %s", session_id)
        return None
    return key


def revoke(key: str) -> None:
    try:
        coordination().permit_take(key)
    except CoordinationUnavailable:
        logger.warning("Slack post approval could not be revoked")


def take(
    source: dict[str, Any],
    tool: dict[str, Any],
    arguments: dict[str, Any],
    *,
    session_id: str | None,
    user_id: str | None,
    actor_user_id: str | None,
) -> bool:
    from app.chat.turn_context import read_turn

    if (
        not session_id
        or not user_id
        or user_id != actor_user_id
        or tool.get("mutating") is not True
        or not has_personal_post_credential(source)
    ):
        return False
    turn = read_turn(session_id)
    if turn is None or turn.is_open() is not True:
        return False
    try:
        return coordination().permit_take(_key(session_id, turn.turn_id, user_id, _digest(source, tool, arguments)))
    except CoordinationUnavailable:
        logger.warning("Slack post approval could not be checked for session %s", session_id)
        return False


def refusal() -> str:
    from app.instance_config import with_brand

    return with_brand(_REFUSAL)
