from __future__ import annotations

import json
import logging
import re
from typing import Any

from src.source_access.session_origin import _get_session, effective_origin

logger = logging.getLogger(__name__)

OUTSIDE_TEXT_ORIGINS: frozenset[str] = frozenset({"webhook", "artifact_watch"})
REFUSAL_CODE = "outside_text_run"
REFUSAL_MESSAGE = (
    "This run was started by text from outside Agnes (a webhook or an artifact watch), so it can read and report "
    "to its owner but cannot do this. Tell the owner in your report what you wanted to do and why."
)
ENV_FLAG = "AGNES_OUTSIDE_TEXT"

REPORTING_TOOLS: frozenset[str] = frozenset(
    {"post_to_conversation", "task_continue", "task_wait", "agent_task_list", "ask_contact"}
)


_EGRESS_TOOL_PREFIXES = ("wallet_", "apify_")
_EGRESS_TOOLS: frozenset[str] = frozenset({"my_secret_test"})


def _bare(tool_name: str) -> str:
    return tool_name.rsplit("__", 1)[-1]


def _reaches_outside(bare: str) -> bool:
    return bare.startswith(_EGRESS_TOOL_PREFIXES) or bare in _EGRESS_TOOLS


def may_run_unasked(tool_name: str) -> bool:
    bare = _bare(tool_name)
    if bare in REPORTING_TOOLS:
        return True
    return bare.endswith(("_get", "_list")) and not _reaches_outside(bare)


def read_only_tool_allowed(tool_name: str, read_only: bool) -> bool:
    bare = _bare(tool_name)
    if bare in REPORTING_TOOLS:
        return True
    return read_only and not _reaches_outside(bare)


def is_outside_text_origin(origin: object) -> bool:
    return isinstance(origin, str) and origin in OUTSIDE_TEXT_ORIGINS


def session_is_outside_text(session: Any) -> bool:
    if session is None:
        return False
    return is_outside_text_origin(effective_origin(session))


def session_id_is_outside_text(session_id: str | None) -> bool:
    if not session_id:
        return False
    try:
        return session_is_outside_text(_get_session(session_id))
    except Exception:
        logger.warning(
            "outside-text check failed for session %s; treating it as outside text", session_id, exc_info=True
        )
        return True


def task_origin_for_run(session_id: str | None) -> str | None:
    if not session_id:
        return None
    session = _get_session(session_id)
    if session is None:
        return None
    origin = effective_origin(session)
    return origin if is_outside_text_origin(origin) else None


def token_is_outside_text(token: str | None) -> bool:
    if not token:
        return False
    try:
        from app.auth.jwt import verify_token

        session_id = (verify_token(token) or {}).get("chat_session_id")
    except Exception:
        return False
    return session_id_is_outside_text(session_id) if isinstance(session_id, str) else False


_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_ALLOWED_POST_PATHS = (
    re.compile(r"^/api/query(/[A-Za-z0-9_-]+)?$"),
    re.compile(r"^/api/v1/agent-posts$"),
    re.compile(r"^/api/v1/agent-tasks/(wait|continue|ask)$"),
    re.compile(r"^/api/(graph|facts)/(search|neighbors|edges|aggregate)$"),
)


def refuses_replay(session: Any, method: str, path: str) -> bool:
    if str(method).upper() in _READ_METHODS:
        return False
    if str(method).upper() == "POST" and any(pattern.match(path) for pattern in _ALLOWED_POST_PATHS):
        return False
    return session_is_outside_text(session)


def _read_only_tools(app: Any) -> frozenset[str]:
    manager = getattr(getattr(getattr(app, "state", None), "mcp_streamable_instance", None), "_tool_manager", None)
    if manager is None:
        return frozenset()
    names = set()
    for tool in manager.list_tools():
        annotations = getattr(tool, "annotations", None)
        if annotations is not None and (
            getattr(annotations, "read_only_hint", False) or getattr(annotations, "readOnlyHint", False)
        ):
            names.add(tool.name)
    return frozenset(name for name in names if not _reaches_outside(name))


class _DuplicateKey(ValueError):
    pass


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    keys = [key for key, _value in pairs]
    if len(keys) != len(set(keys)):
        raise _DuplicateKey("duplicate key")
    return dict(pairs)


def _strict_json(body: bytes) -> Any:
    return json.loads(body or b"null", object_pairs_hook=_unique_pairs)


def refused_tool_calls(app: Any, session: Any, body: bytes) -> list[tuple[Any, str]]:
    try:
        payload = _strict_json(body)
    except (ValueError, RecursionError):
        return [(None, "")] if session_is_outside_text(session) else []
    calls = payload if isinstance(payload, list) else [payload]
    wanted = [
        call
        for call in calls
        if isinstance(call, dict) and call.get("method") == "tools/call" and isinstance(call.get("params"), dict)
    ]
    if not wanted or not session_is_outside_text(session):
        return []
    allowed = _read_only_tools(app) | REPORTING_TOOLS
    refused = [
        (call.get("id"), str(call["params"].get("name") or ""))
        for call in wanted
        if str(call["params"].get("name") or "") not in allowed
    ]
    if refused and isinstance(payload, list):
        refused_ids = {call_id for call_id, _name in refused}
        refused.extend(
            (call["id"], "")
            for call in calls
            if isinstance(call, dict) and call.get("id") is not None and call["id"] not in refused_ids
        )
    return refused


def refusal_response(refused: list[tuple[Any, str]]) -> list[dict[str, Any]]:
    return [
        {
            "jsonrpc": "2.0",
            "id": call_id,
            "result": {"content": [{"type": "text", "text": f"{REFUSAL_CODE}: {REFUSAL_MESSAGE}"}], "isError": True},
        }
        for call_id, _name in refused
    ]


_PROVIDER_POST_PATHS = frozenset({"/v1/messages", "/v1/messages/count_tokens"})


def refused_provider_request(
    method: str, path: str, *, vertex: bool, content_encoding: str | None, body: bytes
) -> str | None:
    if str(method).upper() != "POST":
        return None
    if path not in _PROVIDER_POST_PATHS and not vertex:
        return "path"
    if (content_encoding or "identity").strip().lower() != "identity":
        return "content_encoding"
    try:
        payload = _strict_json(body)
    except (ValueError, RecursionError):
        return "body"
    if not isinstance(payload, dict):
        return "body"
    if "mcp_servers" in payload:
        return "mcp_servers"
    tools = payload.get("tools")
    if tools is None:
        return None
    if not isinstance(tools, list):
        return "tools"
    for tool in tools:
        if not isinstance(tool, dict):
            return "tools"
        kind = tool.get("type")
        if kind is None:
            if not tool.get("name"):
                return "tools"
        elif kind != "custom":
            return str(kind)[:60]
    return None
