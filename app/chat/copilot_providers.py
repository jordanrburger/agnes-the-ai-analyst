from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlparse

from app.chat.copilot_policy import (
    ANTHROPIC_WIRE,
    OPENAI_COMPLETIONS_WIRE,
    OPENAI_RESPONSES_WIRE,
    SUPPORTED_MODELS,
    purpose_for,
)

logger = logging.getLogger(__name__)

PROVIDER_EFFORTS = frozenset({"none", "low", "medium", "high"})
EFFORT_FIELD = "reasoning_effort"
WIRE_BY_KIND = {
    "openai_compat": OPENAI_COMPLETIONS_WIRE,
    "openai": OPENAI_RESPONSES_WIRE,
    "vertex": OPENAI_COMPLETIONS_WIRE,
}
VERTEX_PUBLISHER = "google"
ChatModelBlock = Literal["providers_off", "runtime_off"]


class ChatProviderUnavailable(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ChatProviderModel:
    provider: str
    wire: str
    reasoning_effort: str | None


@dataclass(frozen=True)
class ChatProviderTarget:
    name: str
    kind: str
    wire: str
    base_url: str
    api_key: str
    model: str
    reasoning_effort: str | None


def enabled() -> bool:
    try:
        from connectors.llm.routing import routing_enabled

        return bool(routing_enabled())
    except Exception:
        logger.warning("could not read model routing, treating it as off", exc_info=True)
        return False


def _ai_config() -> dict:
    from app.instance_config import get_value

    ai = get_value("ai", default={})
    return ai if isinstance(ai, dict) else {}


def provider_effort(value: object) -> str | None:
    effort = value.strip().lower() if isinstance(value, str) else ""
    return effort if effort in PROVIDER_EFFORTS else None


def provider_choices(ai_config: dict | None) -> dict[tuple[str, str], ChatProviderModel]:
    from connectors.llm.providers import named_providers

    choices: dict[tuple[str, str], ChatProviderModel] = {}
    for provider in named_providers(ai_config).values():
        wire = WIRE_BY_KIND.get(provider.kind)
        if wire is None:
            continue
        served = ChatProviderModel(provider.name, wire, provider_effort(provider.settings.get(EFFORT_FIELD)))
        for model in provider.models:
            claude_on_vertex = provider.kind == "vertex" and model.lower().rsplit("/", 1)[-1].startswith("claude")
            if model not in SUPPORTED_MODELS and not claude_on_vertex:
                choices[model, provider.name] = served
    return choices


def provider_models(ai_config: dict | None) -> dict[str, ChatProviderModel]:
    from connectors.llm.providers import named_providers

    listed = Counter(model for provider in named_providers(ai_config).values() for model in provider.models)
    return {model: served for (model, _), served in provider_choices(ai_config).items() if listed[model] == 1}


def configured_choices() -> dict[tuple[str, str], ChatProviderModel]:
    return provider_choices(_ai_config())


def chosen_provider(model: str, provider: str, *, ai_config: dict | None = None) -> ChatProviderModel:
    from app.chat.copilot_choice import listed_models
    from connectors.llm.runtime import runtime_enabled

    served = provider_choices(_ai_config() if ai_config is None else ai_config).get((model, provider))
    if (
        served is None
        or model not in listed_models()
        or chat_model_block(served.wire, providers_on=enabled(), runtime_on=runtime_enabled())
    ):
        raise ChatProviderUnavailable("chat_provider_model_unknown", "The chosen provider no longer serves this model.")
    return served


def chat_model_block(wire: str, *, providers_on: bool, runtime_on: bool) -> ChatModelBlock | None:
    if wire == ANTHROPIC_WIRE:
        return None
    if not providers_on:
        return "providers_off"
    if wire == OPENAI_RESPONSES_WIRE and not runtime_on:
        return "runtime_off"
    return None


@dataclass(frozen=True)
class ClaudeNeed:
    field: str
    code: str


NEEDS_CLAUDE_ENGINE = "engine"
NEEDS_CLAUDE_SWITCH = "switch_off"
NEEDS_CLAUDE_MODEL = "claude_model"
CLAUDE_FREE_SWITCHES = ("ai_settings_redesign", "llm_model_routing")


def _model_of(node: object, default: str) -> str:
    model = node.get("model") if isinstance(node, Mapping) else None
    return model.strip() if isinstance(model, str) and model.strip() else default


def claude_needs(
    provider: str, harness: str, copilot: object, ai: object, switch: Callable[[str], bool]
) -> list[ClaudeNeed]:
    from app.chat.copilot_policy import DEFAULT_POLICIES, ROUTING_DEFAULTS
    from app.switches import get_switch
    from connectors.llm.runtime import SWITCH as RUNTIME_SWITCH

    if provider != "docker":
        return [ClaudeNeed("chat.provider", NEEDS_CLAUDE_ENGINE)]
    if harness != "copilot":
        return [ClaudeNeed("chat.harness", NEEDS_CLAUDE_ENGINE)]
    off = [name for name in CLAUDE_FREE_SWITCHES if not switch(name)]
    if off:
        return [ClaudeNeed(".".join(get_switch(name).config_keys), NEEDS_CLAUDE_SWITCH) for name in off]
    settings = copilot if isinstance(copilot, Mapping) else {}
    routing = settings.get("routing")
    routing = routing if isinstance(routing, Mapping) else {}
    served = provider_models(dict(ai) if isinstance(ai, Mapping) else {})
    runtime_on = switch(RUNTIME_SWITCH)
    needs: list[ClaudeNeed] = []

    def check(field: str, model: str) -> None:
        if model not in served:
            needs.append(ClaudeNeed(field, NEEDS_CLAUDE_MODEL))
            return
        block = chat_model_block(served[model].wire, providers_on=True, runtime_on=runtime_on)
        if block is not None:
            needs.append(ClaudeNeed(field, block))

    for tier, default in ROUTING_DEFAULTS.items():
        check(f"chat.copilot.routing.{tier}.model", _model_of(routing.get(tier), default.model))
    tier_needs, needs[:] = list(needs), []
    automatic = False
    for purpose in ("conversation", "work"):
        model = _model_of(settings.get(purpose), DEFAULT_POLICIES[purpose].model)
        if model in served:
            check(f"chat.copilot.{purpose}.model", model)
        elif tier_needs:
            automatic = True
            needs.append(ClaudeNeed(f"chat.copilot.{purpose}.model", NEEDS_CLAUDE_MODEL))
    return needs + (tier_needs if automatic else [])


def claude_need_message(need: ClaudeNeed) -> str:
    from app.api.server_config_layout import FIELDS
    from app.chat.llm_main import NO_CLAUDE_FIX
    from app.switches import get_switch
    from connectors.llm.runtime import SWITCH as RUNTIME_SWITCH

    def label(field: str) -> str:
        return "“" + str(FIELDS.get(field, {}).get("label") or field) + "”"

    if need.code == NEEDS_CLAUDE_ENGINE:
        return (
            "Chat has no Claude provider, and only the Copilot chat engine can run without one. "
            "Keep the Copilot engine, or give chat a Claude provider first."
        )
    if need.code == NEEDS_CLAUDE_SWITCH:
        return (
            f"Chat has no Claude provider, so it runs only on models from named providers, which needs "
            f"{label(need.field)} on. Keep it on, or give chat a Claude provider first."
        )
    if need.code == "runtime_off":
        runtime = ".".join(get_switch(RUNTIME_SWITCH).config_keys)
        return (
            f"Chat has no Claude provider, and this model's provider works only while {label(runtime)} is on. "
            "Turn it on, or pick a model from another named provider."
        )
    return (
        f"Chat has no Claude provider, so this setting needs a model a named provider serves to chat. {NO_CLAUDE_FIX}"
    )


def live_claude_needs(chat_config: object) -> list[ClaudeNeed]:
    from app.instance_config import get_value
    from app.switches import switch_value

    return claude_needs(
        str(getattr(chat_config, "provider", "") or ""),
        str(getattr(chat_config, "harness", "") or ""),
        get_value("chat", "copilot", default={}),
        get_value("ai", default={}),
        lambda name: bool(switch_value(name)),
    )


def chat_needs_claude(chat_config: object) -> bool:
    try:
        return bool(live_claude_needs(chat_config))
    except Exception:
        logger.warning("could not decide whether chat needs Claude, treating it as needed", exc_info=True)
        return True


def unkeyed_default_providers() -> list[str]:
    from app.chat.copilot_policy import DEFAULT_POLICIES, ROUTING_DEFAULTS
    from app.instance_config import get_value
    from connectors.llm.providers import named_providers, provider_status

    copilot = get_value("chat", "copilot", default={})
    settings = copilot if isinstance(copilot, Mapping) else {}
    routing = settings.get("routing")
    routing = routing if isinstance(routing, Mapping) else {}
    ai = _ai_config()
    served = provider_models(ai)
    tiers = [_model_of(routing.get(tier), default.model) for tier, default in ROUTING_DEFAULTS.items()]
    models: list[str] = []
    for purpose in ("conversation", "work"):
        model = _model_of(settings.get(purpose), DEFAULT_POLICIES[purpose].model)
        models += [model] if model in served else tiers
    providers = named_providers(ai)
    names = sorted({served[model].provider for model in models if model in served})
    return [name for name in names if name in providers and provider_status(providers[name])["key_set"] is False]


def configured_models() -> dict[str, ChatProviderModel]:
    return provider_models(_ai_config())


def current_models() -> dict[str, ChatProviderModel]:
    return configured_models() if enabled() else {}


def default_model(surface: object) -> str | None:
    from app.instance_config import get_value

    settings = get_value("chat", "copilot", default={})
    configured = settings.get(purpose_for(surface)) if isinstance(settings, dict) else None
    model = configured.get("model") if isinstance(configured, dict) else None
    return model if isinstance(model, str) and model in configured_models() else None


def _base_url_problem(base_url: object) -> str | None:
    if not isinstance(base_url, str) or not base_url.strip():
        return "has no base_url"
    try:
        parsed = urlparse(base_url.strip())
        _ = parsed.port
    except ValueError:
        return "has a base_url that is not a valid URL"
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return "needs an http or https base_url"
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        return "has a base_url with a user name, password, query or fragment"
    return None


def _endpoint(provider: Any) -> str:
    from src.orchestrator_security import is_llm_base_url_host_allowed

    if provider.kind == "openai":
        from connectors.llm import runtime

        if not runtime.runtime_enabled():
            raise ChatProviderUnavailable(
                "chat_provider_runtime_off",
                f"{provider.path} is an openai provider, which needs the {runtime.SWITCH} switch on",
            )
        return runtime.OPENAI_BASE_URL
    if provider.kind == "vertex":
        from connectors.llm.vertex_provider import invalid_vertex_setting, vertex_api_base

        block = provider.settings.get("vertex")
        vertex = block if isinstance(block, dict) else {}
        project_id = str(vertex.get("project_id") or "").strip()
        region = str(vertex.get("region") or "").strip().lower() or "global"
        if not project_id or invalid_vertex_setting(project_id, region):
            raise ChatProviderUnavailable(
                "chat_provider_unconfigured", f"{provider.path}.vertex needs a valid project_id and region"
            )
        return f"{vertex_api_base(region)}/v1/projects/{project_id}/locations/{region}/endpoints/openapi"
    base_url = provider.settings.get("base_url")
    problem = _base_url_problem(base_url)
    if problem:
        raise ChatProviderUnavailable("chat_provider_unconfigured", f"{provider.path} {problem}")
    assert isinstance(base_url, str)
    if not is_llm_base_url_host_allowed(base_url):
        raise ChatProviderUnavailable(
            "chat_provider_host_not_allowed",
            f"the {provider.path}.base_url host is not on AGNES_LLM_BASE_URL_HOST_ALLOWLIST",
        )
    if provider.settings.get("verify_ssl", True) is not True:
        raise ChatProviderUnavailable(
            "chat_provider_tls_verification_required",
            f"{provider.path} turns certificate checks off, which chat does not support",
        )
    return base_url.strip().rstrip("/")


def _credential(provider: Any) -> str:
    if provider.kind == "vertex":
        from app.auth.vertex_gcp import VertexAuthError, get_vertex_access_token

        try:
            return get_vertex_access_token()
        except VertexAuthError as exc:
            raise ChatProviderUnavailable(
                "chat_provider_credentials_unavailable",
                f"{provider.path} is a vertex provider and the server has no usable Google credentials: {exc}",
            ) from exc
    from connectors.llm.factory import provider_key

    key = provider_key(provider.name)
    if not key:
        raise ChatProviderUnavailable(
            "chat_provider_key_missing",
            f"{provider.path} has no key; set it with agnes admin ai-key set --provider {provider.name}",
        )
    return key


def resolve(model: str, *, provider_name: str | None = None) -> ChatProviderTarget:
    from connectors.llm.providers import named_providers

    if not enabled():
        raise ChatProviderUnavailable(
            "copilot_model_providers_disabled",
            "model routing is off",
        )
    ai_config = _ai_config()
    served = (
        chosen_provider(model, provider_name, ai_config=ai_config)
        if provider_name is not None
        else provider_models(ai_config).get(model)
    )
    if served is None:
        raise ChatProviderUnavailable(
            "chat_provider_model_unknown",
            "no named provider that chat can use lists this model",
        )
    provider = named_providers(ai_config)[served.provider]
    base_url = _endpoint(provider)
    upstream_model = f"{VERTEX_PUBLISHER}/{model}" if provider.kind == "vertex" and "/" not in model else model
    return ChatProviderTarget(
        provider.name,
        provider.kind,
        served.wire,
        base_url,
        _credential(provider),
        upstream_model,
        served.reasoning_effort,
    )
