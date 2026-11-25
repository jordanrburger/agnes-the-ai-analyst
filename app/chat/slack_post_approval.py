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
SLACK_POST_TOOLS = frozenset({"slack_send_message", "slack_schedule_message"})
REFUSAL = "Sending a Slack message needs a fresh approval in Agnes chat for its exact destination and text."
PREVIEW_REFUSAL = "Shorten the Slack message so the whole destination and text can fit on the approval card."
PERMIT_TTL_SECONDS = 60


def is_slack_post(source: dict[str, Any], tool: dict[str, Any]) -> bool:
    return tool.get("original_name") in SLACK_POST_TOOLS and is_slack_source(source)


def _has_personal_post_credential(source: dict[str, Any]) -> bool:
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


def frame_digest(frame: dict[str, Any]) -> str | None:
    from app.api.mcp.foundation_tools import is_reserved_tool_name
    from app.api.mcp.tools_generator import ToolError, passthrough_arguments, passthrough_catalog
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
    elif server == "agnes" and "." in exposed:
        from src.repositories import mcp_sources_repo, tool_registry_repo
        from src.repositories.tool_registry import PASSTHROUGH

        source_name, exposed = exposed.split(".", 1)
        source = mcp_sources_repo().get_by_name(source_name)
        if source is None or not is_slack_source(source):
            return None
        tool = next(
            (
                row
                for row in tool_registry_repo().list_for_source(source["id"])
                if row["exposed_name"] == exposed and row["mode"] == PASSTHROUGH and row.get("enabled", True)
            ),
            None,
        )
    else:
        return None
    if tool is None or source is None or not is_slack_post(source, tool):
        return None
    arguments = frame_arguments(frame)
    if not arguments or frame.get("command_cut") or not frame.get("command"):
        return ""
    try:
        shaped = passthrough_arguments(tool.get("input_schema"), arguments, exposed)
        return _digest(source, tool, shaped)
    except (ToolError, TypeError, ValueError):
        return ""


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
        or not _has_personal_post_credential(source)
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
