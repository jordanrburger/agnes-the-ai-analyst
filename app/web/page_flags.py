from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def is_default_agent(agent_id: str) -> bool:
    from src.repositories import agents_repo

    opened = agents_repo().get_by_id(agent_id)
    return bool(opened and opened.get("is_default"))


def instruction_history_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("agent_instruction_history"))


def agent_artifact_reach_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("agent_artifact_reach"))


def standing_instructions_enabled() -> bool:
    from src.standing_instructions import settings

    return settings.enabled()


def report_actions_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("report_actions"))


def voice_enabled() -> bool:
    from src.voice.config import voice_config

    try:
        return bool(voice_config().enabled)
    except Exception:
        logger.warning("chat page: voice configuration read failed", exc_info=True)
        return False


def voice_page_state() -> dict[str, bool]:
    from src.voice.config import VoiceNotConfigured, require_voice_ready, voice_config

    try:
        available = bool(voice_config().enabled)
    except Exception:
        logger.warning("agents page: voice configuration read failed", exc_info=True)
        return {"available": False, "ready": False}
    if not available:
        return {"available": False, "ready": False}
    try:
        require_voice_ready()
    except VoiceNotConfigured:
        return {"available": True, "ready": False}
    except Exception:
        logger.warning("agents page: voice readiness check failed", exc_info=True)
        return {"available": True, "ready": False}
    return {"available": True, "ready": True}


def chat_pin_to_home_enabled(request: Any = None) -> bool:
    from app.instance_config import artifacts_config, get_home_dashboard_enabled
    from src.repositories import use_pg

    try:
        return bool(get_home_dashboard_enabled(request) and artifacts_config().get("enabled") and use_pg())
    except Exception:
        logger.warning("chat: could not resolve Pin to Home availability", exc_info=True)
        return False


def web_journey_metrics_enabled() -> bool:
    from app.switches import switch_value
    from src.repositories import use_pg

    return bool(switch_value("web_journey_metrics")) and use_pg()
