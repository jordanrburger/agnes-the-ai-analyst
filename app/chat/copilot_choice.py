from __future__ import annotations

import logging
from collections.abc import Collection
from dataclasses import dataclass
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


@dataclass(frozen=True)
class ModelChoice:
    model: str
    provider: str | None = None


def choices(config: Any = None) -> list[ModelChoice]:
    if not enabled(config):
        return []
    from app.chat.copilot_providers import configured_choices, enabled as providers_enabled
    from connectors.llm.runtime import runtime_enabled

    provided = configured_choices() if providers_enabled() else {}
    runtime = runtime_enabled()
    offered = listed_models()
    by_model: dict[str, list[ModelChoice]] = {
        model: [ModelChoice(model)] if model in SUPPORTED_MODELS else [] for model in offered
    }
    for (model, provider), served in provided.items():
        if model in by_model and (runtime or served.wire != OPENAI_RESPONSES_WIRE):
            by_model[model].append(ModelChoice(model, provider))
    return [choice for model in offered for choice in by_model[model]]


def models(config: Any = None) -> list[str]:
    from app.chat.copilot_providers import current_models

    provided = current_models()
    return [choice.model for choice in choices(config) if choice.provider is None or choice.model in provided]


def saved_choice(session: Any) -> ModelChoice | None:
    model = getattr(session, "model", None)
    if not isinstance(model, str) or not model or not getattr(session, "agent_id", None):
        return None
    surface = getattr(session, "surface", None)
    if getattr(surface, "value", surface) != "web":
        return None
    return ModelChoice(model, getattr(session, "model_provider", None))


def chosen_model(session: Any, config: Any = None, *, offered: Collection[str] | None = None) -> str | None:
    saved = saved_choice(session)
    if saved is None:
        return None
    if saved.provider is not None or saved.model in (
        {choice.model for choice in choices(config)} if offered is None else offered
    ):
        return saved.model
    return None


def effective_agent(agent: dict | None, session: Any, config: Any = None) -> dict | None:
    if agent is None or agent.get("deleted_at") is not None or not enabled(config):
        return agent
    pinned = agent.get("model")
    if pinned:
        from app.chat.copilot_providers import configured_models

        pin = copilot_pin(pinned, configured_models())
        if pin != pinned:
            agent = {**agent, "model": pin}
    if agent.get("model"):
        return agent
    saved = saved_choice(session)
    if saved is not None and chosen_model(session, config):
        ambiguous = saved.provider is None and saved.model not in models(config)
        return {**agent, "model": saved.model, "model_provider": saved.provider, "model_requires_provider": ambiguous}
    return agent
