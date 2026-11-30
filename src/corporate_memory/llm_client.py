from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from connectors.llm.base import StructuredExtractor
from connectors.llm.exceptions import LLMAuthError, LLMModelNotFoundError, LLMTimeoutError
from src.session_analysis.llm_model import extractor_model

if TYPE_CHECKING:
    from connectors.llm.routing import RouteDecision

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
    from connectors.llm.factory import provider_settings

    settings = provider_settings(ai)
    return create_extractor_from_env_or_config(
        {**settings, "model": model} if settings and model else settings, model=model or None
    )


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
    from connectors.llm.routing import LabelledExtractor, RouteDecision

    decision = _decide(ai, pinned, workload, purpose)
    if decision.source == "agent_pin" or decision.source.startswith("route:"):
        from connectors.llm import create_routed_extractor

        return create_routed_extractor(workload, purpose=purpose, legacy_model=pinned, ai_config=ai or {})
    inner = _default_model_extractor(
        ai, pinned=pinned, default_model=default_model, fallback_model=fallback_model, owner=owner, setting=setting
    )
    label = RouteDecision(extractor_model(inner) or decision.model, None, "legacy")
    return LabelledExtractor(inner, label, workload, purpose)


def _decide(ai: dict | None, pinned: str, workload: str, purpose: str | None) -> RouteDecision:
    from connectors.llm.routing import resolve_route, routing_enabled

    return resolve_route(workload, purpose, ai_config=ai, legacy_model=pinned, enabled=routing_enabled())


def default_legacy_model(ai: dict | None, *, pinned: str, default_model: str, fallback_model: str) -> str | None:
    if pinned:
        return pinned
    if _provider(ai) not in CLAUDE_PROVIDERS:
        return fallback_model or None
    return default_model


def _default_model_extractor(
    ai: dict | None, *, pinned: str, default_model: str, fallback_model: str, owner: str, setting: str
) -> StructuredExtractor:
    model = default_legacy_model(ai, pinned=pinned, default_model=default_model, fallback_model=fallback_model)
    if pinned or _provider(ai) not in CLAUDE_PROVIDERS:
        return _build(ai, model)
    return DefaultModelExtractor(_build(ai, model), lambda: _build(ai, fallback_model), owner=owner, setting=setting)


MEMORY_WORKLOAD = "corporate_memory"


def _has_purpose_routes(ai: dict | None, workload: str) -> bool:
    prefix = f"{workload}/"
    for name in ("routes", "cascades"):
        section = (ai or {}).get(name)
        if isinstance(section, dict) and any(str(key).startswith(prefix) for key in section):
            return True
    return False


def _memory_fallback_model(ai: dict | None) -> str:
    from connectors.llm.factory import provider_settings

    return _session_analysis_model() if provider_settings(ai) else ""


def memory_legacy_model() -> str | None:
    ai = ai_block()
    return default_legacy_model(
        ai,
        pinned=configured_memory_model(),
        default_model=MEMORY_DEFAULT_MODEL,
        fallback_model=_memory_fallback_model(ai),
    )


def build_memory_extractor() -> StructuredExtractor:
    from connectors.llm.routing import routing_enabled

    ai = ai_block()
    pinned = configured_memory_model()
    fallback_model = _memory_fallback_model(ai)

    def build(purpose: str | None) -> StructuredExtractor:
        return build_default_model_extractor(
            ai,
            pinned=pinned,
            default_model=MEMORY_DEFAULT_MODEL,
            fallback_model=fallback_model,
            owner="corporate memory",
            setting="corporate_memory_v2.model",
            workload=MEMORY_WORKLOAD,
            purpose=purpose,
        )

    if routing_enabled() and _has_purpose_routes(ai, MEMORY_WORKLOAD):
        return PurposeRoutedExtractor(build, lambda purpose: _decide(ai, pinned, MEMORY_WORKLOAD, purpose))
    return build(None)


def configured_brain_pages_model() -> str:
    from app.instance_config import get_value

    return str(get_value("corporate_memory_v2", "brain_pages_model", default="") or "").strip()


def _brain_fallback_model(ai: dict | None, claude_model: str) -> str:
    return claude_model if _provider(ai) in CLAUDE_PROVIDERS else _memory_fallback_model(ai)


def build_brain_pages_extractor() -> StructuredExtractor:
    from connectors.llm.routing import resolve_tier, routing_enabled

    ai = ai_block()
    pinned = configured_brain_pages_model()
    default_model = resolve_tier("standard", ai) or MEMORY_DEFAULT_MODEL
    fallback_model = _brain_fallback_model(ai, MEMORY_DEFAULT_MODEL)

    def build(purpose: str | None) -> StructuredExtractor:
        return build_default_model_extractor(
            ai,
            pinned=pinned,
            default_model=default_model,
            fallback_model=fallback_model,
            owner="brain pages",
            setting="corporate_memory_v2.brain_pages_model",
            workload=MEMORY_WORKLOAD,
            purpose=purpose,
        )

    if routing_enabled() and _has_purpose_routes(ai, MEMORY_WORKLOAD):
        return PurposeRoutedExtractor(build, lambda purpose: _decide(ai, pinned, MEMORY_WORKLOAD, purpose))
    return build(None)


def build_brain_audit_extractor() -> StructuredExtractor:
    from connectors.llm.routing import resolve_tier

    ai = ai_block()
    standard = resolve_tier("standard", ai) or MEMORY_DEFAULT_MODEL
    return build_default_model_extractor(
        ai,
        pinned="",
        default_model=resolve_tier("heavy", ai) or standard,
        fallback_model=_brain_fallback_model(ai, standard),
        owner="brain pages audit",
        setting="ai.tiers.heavy",
        workload=MEMORY_WORKLOAD,
        purpose="brain_pages_audit",
    )


class PurposeRoutedExtractor:
    def __init__(
        self,
        build: Callable[[str | None], StructuredExtractor],
        decide: Callable[[str | None], RouteDecision],
    ) -> None:
        self._build = build
        self._decide = decide
        self._lock = threading.Lock()
        self._default = build(None)
        self._default_decision = decide(None)
        self._by_purpose: dict[str | None, StructuredExtractor] = {None: self._default}
        self._local = threading.local()

    def _for(self, purpose: str | None) -> StructuredExtractor:
        with self._lock:
            extractor = self._by_purpose.get(purpose)
            if extractor is None:
                routed = self._decide(purpose) != self._default_decision
                extractor = self._build(purpose) if routed else self._default
                self._by_purpose[purpose] = extractor
        self._local.last = extractor
        return extractor

    def _last(self) -> StructuredExtractor:
        return getattr(self._local, "last", self._default)

    @property
    def last_usage(self) -> Any:
        return getattr(self._last(), "last_usage", None)

    @property
    def _model(self) -> str:
        return extractor_model(self._last())

    @property
    def model(self) -> str:
        return extractor_model(self._last())

    def extract_json(self, *args: Any, **kwargs: Any) -> dict:
        from src.observability.llm_context import current_llm_context

        return self._for(current_llm_context().purpose).extract_json(*args, **kwargs)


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
