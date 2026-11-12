from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from src.product_events import emit

logger = logging.getLogger(__name__)


def _session_owner(user_id: str | None, username: str | None) -> dict[str, Any] | str | None:
    from src.repositories import users_repo

    if user_id:
        return users_repo().get_by_id(user_id)
    if "@" in (username or ""):
        email = str(username).strip().lower()
        return users_repo().get_by_email_ci(email) or email
    return None


def record_session_summary(summary: Mapping[str, Any], *, client_name: str | None, conn: Any = None) -> str | None:
    session_file = summary.get("session_file")
    try:
        from services.session_processors.usage_lib import is_chat_export

        session_id = str(summary.get("session_id") or "")
        ended_at = summary.get("ended_at")
        if ended_at is None or not session_file or is_chat_export(session_file, session_id):
            return None
        if not emit.enabled():
            return None
        return emit.record(
            "session.ended",
            actor=_session_owner(summary.get("user_id"), summary.get("username")),
            actor_kind="system",
            occurred_at=ended_at,
            object_id=session_id,
            client_kind="cli",
            client_name=client_name,
            duration_ms=(summary.get("active_seconds") or 0) * 1000,
            source_ref=("usage_session", session_file),
            upsert=True,
            attrs={
                "turns": summary.get("user_messages"),
                "tool_calls": summary.get("tool_calls"),
                "tool_errors": summary.get("tool_errors"),
                "mcp_calls": summary.get("mcp_calls"),
                "model": summary.get("primary_model"),
                "origin": summary.get("origin"),
                "tokens_in": summary.get("input_tokens"),
                "tokens_out": summary.get("output_tokens"),
            },
            conn=conn,
        )
    except Exception:
        logger.warning("product events: could not record the session event for %s", session_file, exc_info=True)
        return None
