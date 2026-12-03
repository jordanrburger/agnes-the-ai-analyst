from __future__ import annotations

import json
import logging
from typing import Any

from app.chat.agent_profile import scope_fingerprint
from app.chat.types import Surface
from app.coordination.base import CoordinationUnavailable
from app.coordination.factory import coordination
from src.agent_tool_preflight import connections_scope, failed_snapshot, run_start_toolset

logger = logging.getLogger(__name__)

TOOLSET_KV_PREFIX = "chat:toolset:"
TOOLSET_KV_TTL_SEC = 30 * 24 * 3600
SCOPE_STAMP = "scope_fingerprint"


def toolset_surface(surface: Any) -> str:
    return "api" if str(getattr(surface, "value", surface)) == Surface.API.value else "interactive"


def remember(chat_id: str, snapshot: dict[str, Any]) -> None:
    try:
        coordination().kv_set(TOOLSET_KV_PREFIX + chat_id, json.dumps(snapshot), ttl_s=TOOLSET_KV_TTL_SEC)
    except CoordinationUnavailable:
        logger.warning("chat: could not share the tool snapshot of session %s across gateways", chat_id)


def recall(chat_id: str) -> dict[str, Any] | None:
    try:
        raw = coordination().kv_get(TOOLSET_KV_PREFIX + chat_id)
    except CoordinationUnavailable:
        return None
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _scope_of(agent: dict[str, Any]) -> str | None:
    try:
        return scope_fingerprint(agent)
    except Exception:
        logger.warning("tool snapshot: could not read the scope of agent %s", agent.get("id"), exc_info=True)
        return None


def _recall_current(chat_id: str, stamp: str | None) -> dict[str, Any] | None:
    recalled = recall(chat_id)
    if recalled is None or stamp is None or recalled.pop(SCOPE_STAMP, None) != stamp:
        return None
    return recalled


def _take_snapshot(
    chat_id: str, agent: dict[str, Any], caller_user_id: str | None, surface: Any, stamp: str | None
) -> dict[str, Any] | None:
    snapshot = run_start_toolset(agent, caller_user_id, toolset_surface(surface))
    if snapshot is not None and stamp is not None:
        remember(chat_id, {**snapshot, SCOPE_STAMP: stamp})
    return snapshot


def snapshot_for_chat(
    chat_id: str, agent: dict[str, Any] | None, caller_user_id: str | None, surface: Any
) -> dict[str, Any] | None:
    if not agent:
        return None
    stamp = _scope_of(agent)
    recalled = _recall_current(chat_id, stamp)
    if recalled is not None:
        return recalled
    return _take_snapshot(chat_id, agent, caller_user_id, surface, stamp)


def snapshot_for_session(session: Any, agent: dict[str, Any] | None) -> dict[str, Any] | None:
    if not agent:
        return None
    stamp = _scope_of(agent)
    recalled = _recall_current(session.id, stamp)
    if recalled is not None:
        return recalled
    caller_id = None
    try:
        from src.repositories import users_repo

        caller = users_repo().get_by_email(session.user_email) if session.user_email else None
        caller_id = str(caller["id"]) if caller else None
    except Exception:
        logger.warning("tool snapshot: could not resolve %s to a user", session.user_email, exc_info=True)
        return failed_snapshot(toolset_surface(session.surface), connections_scope(agent))
    return _take_snapshot(session.id, agent, caller_id, session.surface, stamp)
