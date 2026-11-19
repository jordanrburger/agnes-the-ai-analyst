from __future__ import annotations

import importlib
import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial
from typing import Any

from src.observability.llm_context import llm_context

from .base import StructuredExtractor
from .factory import DEFAULT_MODEL, MODEL_TIERS
from .providers import providers_listing

logger = logging.getLogger(__name__)

SWITCH = "llm_model_routing"
TIERS: tuple[str, ...] = ("light", "standard", "heavy")
TIER_ALIASES: dict[str, str] = {"haiku": "light", "sonnet": "standard", "opus": "heavy"}
CLAUDE_ONLY_WORKLOADS: frozenset[str] = frozenset(
    {"auto_title", "readiness", "extraction", "ocr", "vision", "anonymization", "store_guardrails", "admin_ask"}
)
MODEL_ONLY_WORKLOADS: frozenset[str] = CLAUDE_ONLY_WORKLOADS | {"agent_review"}
_TIER_FALLBACK_KEYS = {"light": "haiku", "standard": "sonnet", "heavy": "opus"}
CONTEXT_WINDOWS: dict[str, int] = {
    "claude-haiku-4-5": 200000,
    "claude-haiku-5-5": 1000000,
    "claude-sonnet-5-5": 1000000,
    "claude-sonnet-5": 1000000,
    "claude-sonnet-4-6": 1000000,
    "claude-opus-4-6": 1000000,
    "claude-opus-4-7": 1000000,
    "claude-opus-4-8": 1000000,
    "claude-opus-5-5": 1000000,
    "claude-opus-5": 1000000,
    "claude-fable-5": 1000000,
}


CALL_SITE_DEFAULTS: dict[str, tuple[str | None, str | None]] = {
    "auto_title": (None, "light"),
    "anonymization/ner_detect": ("src.anonymization_ner:legacy_default_model", None),
    "extraction": ("connectors.sharepoint.facts_model:legacy_model", None),
    "ocr/scan_ocr": ("src.ingest.scan_ocr:legacy_default_model", None),
    "vision/image_caption": ("src.ingest.vision:legacy_model", None),
    "store_guardrails/llm_review": ("app.instance_config:get_guardrails_review_model", None),
    "store_guardrails/craft_review": ("app.instance_config:get_guardrails_review_model", None),
    "artifacts/artifact_code_review": ("src.artifacts.code_review:legacy_model", None),
    "artifacts/artifact_code_review_probe": ("src.artifacts.code_review:legacy_model", None),
    "artifacts/editor_assistant_turn": ("src.artifacts.editor_assistant:legacy_model", None),
    "chat/standing_instruction_capture": ("src.standing_instructions.settings:extractor_model", None),
    "session_analysis/session_facets": ("app.worker.kinds_session_facets:facets_legacy_model", None),
    "session_analysis/session_taxonomy": ("app.worker.kinds_session_taxonomy:naming_legacy_model", None),
    "session_analysis/sensitivity": ("app.worker.kinds_session_facets:facets_legacy_model", None),
    "corporate_memory": ("src.corporate_memory.llm_client:memory_legacy_model", None),
    "issue_triage/issue_triage": ("src.issue_triage:triage_legacy_model", None),
    "session_analysis/skill_draft": ("app.worker.kinds_session_facets:facets_legacy_model", None),
    "session_analysis/memory_use_judge": ("app.worker.kinds_session_facets:facets_legacy_model", None),
    "admin_ask/telemetry_ask": ("app.api.admin_usage:ask_legacy_model", None),
    "readiness": ("app.chat.readiness:probe_model", None),
    "builder/agent_avatar_role": ("app.agent_avatar_ai:avatar_role_model", None),
}
UNROUTED_CALL_SITES: frozenset[str] = frozenset(
    {
        "readiness",
        "builder/agent_avatar_role",
        "chat/completion",
        "agent_api/completion",
        "corporate_memory/memory_check_run",
        "session_analysis/shadow_compare",
    }
)
RESOLVER_PURPOSES: dict[str, str | None] = {
    "auto_title/auto_title": None,
    "extraction/facts_extraction": None,
    "extraction/facts_retry": None,
    "extraction/facts_batch": None,
    "ocr/scan_ocr_retry": "scan_ocr",
}
DERIVED_CALL_SITES: dict[str, str] = {
    "store_guardrails/llm_review_second_opinion": "src.store_guardrails.llm_review:second_opinion_route",
}


@dataclass(frozen=True)
class RouteDecision:
    model: str
    cascade_model: str | None
    source: str
    provider: str | None = None
    cascade_provider: str | None = None
    fallback_models: tuple[str, ...] = ()


class LabelledExtractor:
    def __init__(
        self,
        inner: StructuredExtractor,
        decision: RouteDecision,
        workload: str,
        purpose: str | None,
    ) -> None:
        self._inner = inner
        self._workload = workload
        self._purpose = purpose
        self.decision = decision

    def __getattr__(self, name: str) -> Any:
        if name in ("_inner", "_workload", "_purpose", "decision"):
            raise AttributeError(name)
        return getattr(self._inner, name)

    def extract_json(
        self,
        prompt: str,
        max_tokens: int,
        json_schema: dict,
        schema_name: str,
        system: str | None = None,
        *,
        timeout_s: float | None = None,
        max_attempts: int | None = None,
        before_attempt: Callable[[], None] | None = None,
    ) -> dict:
        with llm_context(workload=self._workload, purpose=self._purpose, route_source=self.decision.source):
            return self._inner.extract_json(
                prompt,
                max_tokens,
                json_schema,
                schema_name,
                system,
                timeout_s=timeout_s,
                max_attempts=max_attempts,
                before_attempt=before_attempt,
            )


def routing_enabled() -> bool:
    try:
        from app.switches import switch_value

        return bool(switch_value(SWITCH))
    except Exception:
        logger.warning("could not read the %s switch, treating it as off", SWITCH, exc_info=True)
        return False


def route_key(workload: str, purpose: str | None) -> str:
    return f"{workload}/{purpose}" if purpose else workload


def follows_routes(workload: str, purpose: str | None) -> bool:
    return workload not in UNROUTED_CALL_SITES and route_key(workload, purpose) not in UNROUTED_CALL_SITES


def route_followed(key: str) -> bool:
    workload, _, purpose = key.partition("/")
    return follows_routes(workload, purpose or None) and key not in RESOLVER_PURPOSES and key not in DERIVED_CALL_SITES


def resolver_purpose(workload: str, purpose: str | None) -> str | None:
    return RESOLVER_PURPOSES.get(route_key(workload, purpose), purpose)


def call_site_defaults(workload: str, purpose: str | None) -> tuple[str | None, str | None]:
    key = route_key(workload, purpose)
    if key not in CALL_SITE_DEFAULTS:
        key = workload
    path, tier = CALL_SITE_DEFAULTS.get(key, (None, None))
    if not path:
        return None, tier
    module, _, name = path.partition(":")
    try:
        model = getattr(importlib.import_module(module), name)()
    except Exception:
        logger.warning("could not read the legacy model of %s from %s", key, path, exc_info=True)
        return None, tier
    return (model if isinstance(model, str) else None), tier


def derived_route(workload: str, purpose: str | None, *, ai_config: dict | None, enabled: bool) -> RouteDecision | None:
    key = route_key(workload, purpose)
    path = DERIVED_CALL_SITES.get(key)
    if not path:
        return None
    module, _, name = path.partition(":")
    try:
        decision = getattr(importlib.import_module(module), name)(ai_config, enabled=enabled)
    except Exception:
        logger.warning("could not derive the model of %s from %s", key, path, exc_info=True)
        return None
    return decision if isinstance(decision, RouteDecision) else None


def _clean(value: object) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _section(ai_config: dict | None, name: str) -> dict:
    value = (ai_config or {}).get(name)
    return value if isinstance(value, dict) else {}


def _canonical_tier(name: str) -> str | None:
    lowered = name.strip().lower()
    if lowered in TIERS:
        return lowered
    return TIER_ALIASES.get(lowered)


def context_window(model: str) -> int | None:
    matches = [key for key in CONTEXT_WINDOWS if model.startswith(key)]
    return CONTEXT_WINDOWS[max(matches, key=len)] if matches else None


def tier_of(name: str) -> str | None:
    return _canonical_tier(name)


def resolve_tier(name: str, ai_config: dict | None) -> str | None:
    tier = _canonical_tier(name)
    if tier is None:
        return None
    configured = _clean(_section(ai_config, "tiers").get(tier))
    if configured:
        return configured
    return MODEL_TIERS[_TIER_FALLBACK_KEYS[tier]]


def next_tier_model(model: str, ai_config: dict | None, *, enabled: bool) -> str | None:
    if enabled:
        ladder = [resolve_tier(tier, ai_config) or tier for tier in TIERS]
    else:
        ladder = [MODEL_TIERS[_TIER_FALLBACK_KEYS[tier]] for tier in TIERS]
    if model not in ladder:
        return None
    return next((candidate for candidate in ladder[ladder.index(model) + 1 :] if candidate != model), model)


def resolve_target(target: str, ai_config: dict | None) -> str:
    return resolve_tier(target, ai_config) or target.strip()


def fallback_targets(value: object) -> list[str]:
    if not isinstance(value, str):
        return []
    return [part.strip() for part in value.split(",") if part.strip()]


def _fallback_models(key: str, model: str, ai_config: dict | None) -> tuple[str, ...]:
    targets = fallback_targets(_section(ai_config, "fallbacks").get(key))
    resolved = dict.fromkeys(resolve_target(target, ai_config) for target in targets)
    return tuple(candidate for candidate in resolved if candidate != model)


def _matched_route(workload: str, purpose: str | None, ai_config: dict | None) -> tuple[str, str] | None:
    routes = _section(ai_config, "routes")
    keys = [route_key(workload, purpose)] if purpose else []
    keys.append(workload)
    for key in keys:
        value = _clean(routes.get(key))
        if value:
            return key, value
    return None


def followed_route_key(workload: str, purpose: str | None, ai_config: dict | None) -> str | None:
    if not follows_routes(workload, purpose) or route_key(workload, purpose) in DERIVED_CALL_SITES:
        return None
    matched = _matched_route(workload, resolver_purpose(workload, purpose), ai_config)
    return matched[0] if matched else None


def uses_named_providers(workload: str, source: str, *, enabled: bool) -> bool:
    return enabled and workload not in MODEL_ONLY_WORKLOADS and source.startswith(("route:", "default_tier:"))


def _named_provider(model: str | None, ai_config: dict | None) -> str | None:
    listing = providers_listing(model, ai_config)
    return listing[0].name if len(listing) == 1 else None


def resolve_route(
    workload: str,
    purpose: str | None = None,
    *,
    ai_config: dict | None,
    agent_model: str | None = None,
    legacy_model: str | None = None,
    default_tier: str | None = None,
    enabled: bool,
) -> RouteDecision:
    decision = _resolve_routed(
        workload,
        purpose,
        ai_config=ai_config,
        agent_model=agent_model,
        legacy_model=legacy_model,
        default_tier=default_tier,
        enabled=enabled,
    )
    if not uses_named_providers(workload, decision.source, enabled=enabled):
        return decision
    return replace(
        decision,
        provider=_named_provider(decision.model, ai_config),
        cascade_provider=_named_provider(decision.cascade_model, ai_config),
    )


def _resolve_routed(
    workload: str,
    purpose: str | None,
    *,
    ai_config: dict | None,
    agent_model: str | None,
    legacy_model: str | None,
    default_tier: str | None,
    enabled: bool,
) -> RouteDecision:
    resolve = partial(
        _resolve_route,
        workload,
        purpose,
        ai_config=ai_config,
        agent_model=agent_model,
        legacy_model=legacy_model,
        default_tier=default_tier,
    )
    decision = resolve(enabled=enabled)
    if not enabled or workload not in CLAUDE_ONLY_WORKLOADS:
        return decision
    rejected = next(
        (m for m in (decision.model, decision.cascade_model) if m and not m.startswith("claude-")),
        None,
    )
    if rejected is None:
        return decision
    fallback = resolve(enabled=False)
    if fallback == decision:
        return decision
    logger.warning(
        "%s accepts only Claude models; ignoring %s for %s (from %s) and resolving as with routing off",
        workload,
        rejected,
        route_key(workload, purpose),
        decision.source,
    )
    return fallback


def _resolve_route(
    workload: str,
    purpose: str | None,
    *,
    ai_config: dict | None,
    agent_model: str | None,
    legacy_model: str | None,
    default_tier: str | None,
    enabled: bool,
) -> RouteDecision:
    pinned = _clean(agent_model)
    if pinned:
        return RouteDecision(pinned, None, "agent_pin")

    legacy = _clean(legacy_model)
    if enabled:
        matched = _matched_route(workload, purpose, ai_config)
        if matched:
            key, value = matched
            routed = resolve_target(value, ai_config)
            cascade = _clean(_section(ai_config, "cascades").get(key))
            return RouteDecision(
                routed,
                resolve_target(cascade, ai_config) if cascade else None,
                f"route:{key}",
                fallback_models=_fallback_models(key, routed, ai_config),
            )
    if legacy:
        return RouteDecision(legacy, None, "legacy")
    tier = _canonical_tier(default_tier) if default_tier else None
    if tier:
        model = resolve_tier(tier, ai_config) if enabled else MODEL_TIERS[_TIER_FALLBACK_KEYS[tier]]
        return RouteDecision(model or DEFAULT_MODEL, None, f"default_tier:{tier}")

    configured = _clean((ai_config or {}).get("model"))
    if configured:
        return RouteDecision(configured, None, "ai.model")
    return RouteDecision(DEFAULT_MODEL, None, "default")


def route_model(
    workload: str,
    purpose: str | None = None,
    *,
    legacy_model: str | None = None,
    default_tier: str | None = None,
) -> str:
    from .factory import _load_ai_config_or_none

    return resolve_route(
        workload,
        purpose,
        ai_config=_load_ai_config_or_none(),
        legacy_model=legacy_model,
        default_tier=default_tier,
        enabled=routing_enabled(),
    ).model
