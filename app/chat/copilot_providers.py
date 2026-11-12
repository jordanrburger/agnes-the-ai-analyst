from __future__ import annotations

import logging
from collections import Counter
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

SWITCH = "copilot_model_providers"
PROVIDER_EFFORTS = frozenset({"low", "medium", "high"})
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


def enabled() -> bool:
    try:
        from app.switches import switch_value
        from connectors.llm.routing import routing_enabled

        return bool(switch_value(SWITCH)) and routing_enabled()
    except Exception:
        logger.warning("could not read the %s switch, treating it as off", SWITCH, exc_info=True)
        return False


def _ai_config() -> dict:
    from app.instance_config import get_value

    ai = get_value("ai", default={})
    return ai if isinstance(ai, dict) else {}


def provider_effort(value: object) -> str | None:
    effort = value.strip().lower() if isinstance(value, str) else ""
    return effort if effort in PROVIDER_EFFORTS else None


def provider_models(ai_config: dict | None) -> dict[str, ChatProviderModel]:
    from connectors.llm.providers import named_providers

    providers = list(named_providers(ai_config).values())
    listed = Counter(model for provider in providers for model in provider.models)
    models: dict[str, ChatProviderModel] = {}
    for provider in providers:
        wire = WIRE_BY_KIND.get(provider.kind)
        if wire is None:
            continue
        effort = provider_effort(provider.settings.get(EFFORT_FIELD))
        for model in provider.models:
            claude_on_vertex = provider.kind == "vertex" and model.lower().rsplit("/", 1)[-1].startswith("claude")
            if listed[model] == 1 and model not in SUPPORTED_MODELS and not claude_on_vertex:
                models[model] = ChatProviderModel(provider.name, wire, effort)
    return models


def chat_model_block(wire: str, *, providers_on: bool, runtime_on: bool) -> ChatModelBlock | None:
    if wire == ANTHROPIC_WIRE:
        return None
    if not providers_on:
        return "providers_off"
    if wire == OPENAI_RESPONSES_WIRE and not runtime_on:
        return "runtime_off"
    return None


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


def resolve(model: str) -> ChatProviderTarget:
    from connectors.llm.providers import named_providers

    if not enabled():
        raise ChatProviderUnavailable(
            "copilot_model_providers_disabled",
            f"the {SWITCH} switch or model routing is off",
        )
    ai_config = _ai_config()
    served = provider_models(ai_config).get(model)
    if served is None:
        raise ChatProviderUnavailable(
            "chat_provider_model_unknown",
            "no named provider that chat can use lists this model",
        )
    provider = named_providers(ai_config)[served.provider]
    base_url = _endpoint(provider)
    upstream_model = f"{VERTEX_PUBLISHER}/{model}" if provider.kind == "vertex" and "/" not in model else model
    return ChatProviderTarget(
        provider.name, provider.kind, served.wire, base_url, _credential(provider), upstream_model
    )
