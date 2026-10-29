from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Any

from connectors.llm.base import StructuredExtractor
from connectors.llm.exceptions import LLMAuthError, LLMModelNotFoundError, LLMTimeoutError
from src.session_analysis.llm_model import extractor_model

logger = logging.getLogger(__name__)

MEMORY_DEFAULT_MODEL = "claude-haiku-5-5"
CLAUDE_PROVIDERS = (None, "anthropic", "vertex")
PERMISSION_DENIED_STATUS = 403


def default_model_unreachable(exc: BaseException) -> bool:
    if isinstance(exc, LLMModelNotFoundError):
        return True
    return isinstance(exc, LLMAuthError) and getattr(exc.__cause__, "status_code", None) == PERMISSION_DENIED_STATUS


def configured_memory_model() -> str:
    from app.instance_config import get_value

    return str(get_value("corporate_memory_v2", "model", default="") or "").strip()


def ai_block() -> dict | None:
    try:
        from app.instance_config import get_value

        ai = get_value("ai", default=None)
    except Exception:
        logger.warning("could not read the ai: block", exc_info=True)
        return None
    return ai if isinstance(ai, dict) and ai else None


def _provider(ai: dict | None) -> str | None:
    from connectors.llm.factory import configured_provider

    return configured_provider(ai) if ai else None


def _session_analysis_model() -> str:
    from app.instance_config import get_value

    return str(get_value("session_analysis", "model", default="") or "").strip()


def _build(ai: dict | None, model: str | None) -> StructuredExtractor:
    from connectors.llm import create_extractor_from_env_or_config

    return create_extractor_from_env_or_config({**ai, "model": model} if ai and model else ai, model=model or None)


def build_default_model_extractor(
    ai: dict | None,
    *,
    pinned: str,
    default_model: str,
    fallback_model: str,
    owner: str,
    setting: str,
    workload: str,
    purpose: str | None = None,
) -> StructuredExtractor:
    from connectors.llm.routing import LabelledExtractor, resolve_route, routing_enabled

    decision = resolve_route(workload, purpose, ai_config=ai, legacy_model=pinned, enabled=routing_enabled())
    if decision.source == "agent_pin" or decision.source.startswith("route:"):
        from connectors.llm import create_routed_extractor

        return create_routed_extractor(workload, purpose=purpose, legacy_model=pinned, ai_config=ai or {})
    inner = _default_model_extractor(
        ai, pinned=pinned, default_model=default_model, fallback_model=fallback_model, owner=owner, setting=setting
    )
    return LabelledExtractor(inner, decision, workload, purpose)


def _default_model_extractor(
    ai: dict | None, *, pinned: str, default_model: str, fallback_model: str, owner: str, setting: str
) -> StructuredExtractor:
    if pinned:
        return _build(ai, pinned)
    if _provider(ai) not in CLAUDE_PROVIDERS:
        return _build(ai, fallback_model)
    primary = _build(ai, default_model)
    return DefaultModelExtractor(primary, lambda: _build(ai, fallback_model), owner=owner, setting=setting)


def build_memory_extractor() -> StructuredExtractor:
    ai = ai_block()
    pinned = configured_memory_model()
    return build_default_model_extractor(
        ai,
        pinned=pinned,
        default_model=MEMORY_DEFAULT_MODEL,
        fallback_model=_session_analysis_model() if ai else "",
        owner="corporate memory",
        setting="corporate_memory_v2.model",
        workload="corporate_memory",
    )


class DefaultModelExtractor:
    def __init__(
        self,
        primary: StructuredExtractor,
        fallback: Callable[[], StructuredExtractor],
        *,
        owner: str,
        setting: str,
    ) -> None:
        self._active = primary
        self._fallback = fallback
        self._owner = owner
        self._setting = setting
        self._fell_back = False
        self._lock = threading.Lock()

    @property
    def model(self) -> str:
        return extractor_model(self._active)

    def _switch(self, failed: StructuredExtractor, exc: Exception) -> StructuredExtractor:
        with self._lock:
            if self._active is failed:
                replacement = self._fallback()
                failed_model = extractor_model(failed)
                if extractor_model(replacement) == failed_model:
                    raise exc
                logger.warning(
                    "%s: the default model %r is not reachable on this instance (%s); using %r "
                    "for this run. Enable it with the provider, or set %s in /admin/server-config.",
                    self._owner,
                    failed_model,
                    type(exc).__name__,
                    extractor_model(replacement),
                    self._setting,
                )
                self._active = replacement
                self._fell_back = True
            return self._active

    def extract_json(self, *args: Any, **kwargs: Any) -> dict:
        current = self._active
        if self._fell_back:
            return current.extract_json(*args, **kwargs)
        started = time.monotonic()
        try:
            return current.extract_json(*args, **kwargs)
        except (LLMModelNotFoundError, LLMAuthError) as exc:
            if not default_model_unreachable(exc):
                raise
            replacement = self._switch(current, exc)
            return replacement.extract_json(*args, **_remaining_budget(kwargs, time.monotonic() - started))


def _remaining_budget(kwargs: dict[str, Any], elapsed: float) -> dict[str, Any]:
    timeout_s = kwargs.get("timeout_s")
    if timeout_s is None:
        return kwargs
    remaining = timeout_s - elapsed
    if remaining <= 0:
        raise LLMTimeoutError("the call budget ran out before the fallback model could be tried")
    return {**kwargs, "timeout_s": remaining}
