from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

from src.agent_exchanges import settings

logger = logging.getLogger(__name__)

REFUSAL_CODE = "exchange_answer_read_only"
ALLOWED_TOOLS = frozenset(
    {
        "channel_reply_propose",
        "channel_reply_send",
        "channel_thread_wait",
        "task_wait",
        "task_continue",
        "agent_task_list",
        "my_sharing_rules_get",
    }
)
_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_ALLOWED_POST_PATHS = (
    re.compile(r"^/api/query(/[A-Za-z0-9_-]+)?$"),
    re.compile(r"^/api/v1/agents/[^/]+/delegate$"),
    re.compile(r"^/api/v1/agent-exchanges/(propose|send)$"),
    re.compile(r"^/api/v1/agent-thread-waits$"),
    re.compile(r"^/api/v1/agent-tasks/(wait|continue)$"),
)
_CACHE_SECONDS = 20.0
_cache: dict[str, tuple[float, bool]] = {}


def is_answer_session(session_id: str | None) -> bool:
    if not session_id or not settings.enabled():
        return False
    now = time.monotonic()
    hit = _cache.get(session_id)
    if hit is not None and now - hit[0] < _CACHE_SECONDS:
        return hit[1]
    try:
        from src.repositories import agent_exchanges_repo

        value = bool(agent_exchanges_repo().is_answer_session(session_id))
    except Exception:
        logger.warning("agent exchange guard: could not classify session %s; refusing", session_id, exc_info=True)
        return True
    if value:
        if len(_cache) > 2000:
            _cache.clear()
        _cache[session_id] = (now, value)
    return value


def refuses_replay(session_id: str | None, method: str, path: str) -> bool:
    if str(method).upper() in _READ_METHODS:
        return False
    if any(pattern.match(path) for pattern in _ALLOWED_POST_PATHS) and str(method).upper() == "POST":
        return False
    return is_answer_session(session_id)


def refuses_session(session_id: str | None) -> bool:
    return is_answer_session(session_id)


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
    return frozenset(names)


def refused_tool_calls(app: Any, session_id: str | None, body: bytes) -> list[tuple[Any, str]]:
    try:
        payload = json.loads(body or b"null")
    except ValueError:
        return []
    calls = payload if isinstance(payload, list) else [payload]
    wanted = [
        c
        for c in calls
        if isinstance(c, dict) and c.get("method") == "tools/call" and isinstance(c.get("params"), dict)
    ]
    if not wanted or not is_answer_session(session_id):
        return []
    allowed = _read_only_tools(app) | ALLOWED_TOOLS
    refused = []
    for call in wanted:
        name = str(call["params"].get("name") or "")
        if name not in allowed:
            refused.append((call.get("id"), name))
    return refused


def refusal_response(refused: list[tuple[Any, str]]) -> list[dict[str, Any]]:
    out = []
    for call_id, name in refused:
        out.append(
            {
                "jsonrpc": "2.0",
                "id": call_id,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": (
                                f"{REFUSAL_CODE}: '{name}' changes something, and a run that prepares an answer for "
                                "another person's agent may only read. Propose the answer with channel_reply_propose."
                            ),
                        }
                    ],
                    "isError": True,
                },
            }
        )
    return out
