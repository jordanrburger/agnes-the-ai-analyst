"""Chat user memory — whether the feature exists on this instance right now.

Three things have to hold, and each is read on every call: the switch
(`features.chat_user_memory`, live), the Postgres app-state backend (the
feature's columns are Postgres-only under the A3 ratchet), and agent
profiles (the notebook belongs to the user's default agent).
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def chat_user_memory_available() -> bool:
    try:
        from app.instance_config import get_agent_profiles_enabled
        from app.switches import switch_value
        from src.repositories import use_pg

        return bool(switch_value("chat_user_memory")) and bool(use_pg()) and bool(get_agent_profiles_enabled())
    except Exception:
        logger.exception("chat user memory: availability could not be resolved; treating it as unavailable")
        return False
