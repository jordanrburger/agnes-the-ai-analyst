from __future__ import annotations

import logging
from collections.abc import Collection
from typing import Any

from app.chat.copilot_policy import OPENAI_RESPONSES_WIRE, SUPPORTED_MODELS, copilot_enabled, copilot_pin

logger = logging.getLogger(__name__)

CACHE_SECONDS = 300


def enabled(config: Any = None) -> bool:
    try:
        return bool(copilot_enabled(config))
    except Exception:
        logger.warning("could not read the Copilot engine state, treating it as off", exc_info=True)
        return False


def listed_models(settings: Any = None) -> list[str]:
    if settings is None:
        from app.instance_config import get_value

        settings = get_value("chat", "copilot", default={})
    choice = settings.get("choice") if isinstance(settings, dict) else None
    models = choice.get("models") if isinstance(choice, dict) else None
    if not isinstance(models, list):
        return []
    return list(dict.fromkeys(model.strip() for model in models if isinstance(model, str) and model.strip()))


def models(config: Any = None) -> list[str]:
    if not enabled(config):
        return []
    from app.chat.copilot_providers import current_models
    from connectors.llm.runtime import runtime_enabled

    provided = current_models()
    if not runtime_enabled():
        provided = {model: served for model, served in provided.items() if served.wire != OPENAI_RESPONSES_WIRE}
    return [model for model in listed_models() if model in SUPPORTED_MODELS or model in provided]


def chosen_model(session: Any, config: Any = None, *, offered: Collection[str] | None = None) -> str | None:
    model = getattr(session, "model", None)
    if not isinstance(model, str) or not model or not getattr(session, "agent_id", None):
        return None
    surface = getattr(session, "surface", None)
    if getattr(surface, "value", surface) != "web":
        return None
    return model if model in (models(config) if offered is None else offered) else None


def effective_agent(agent: dict | None, session: Any, config: Any = None) -> dict | None:
    if agent is None or agent.get("deleted_at") is not None:
        return agent
    pinned = agent.get("model")
    if pinned and enabled(config):
        from app.chat.copilot_providers import configured_models

        pin = copilot_pin(pinned, configured_models())
        if pin != pinned:
            agent = {**agent, "model": pin}
    if agent.get("model"):
        return agent
    chosen = chosen_model(session, config)
    return {**agent, "model": chosen} if chosen else agent
