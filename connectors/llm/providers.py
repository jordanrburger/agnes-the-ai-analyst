from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from src.observability.llm_context import llm_context

from .base import StructuredExtractor

logger = logging.getLogger(__name__)

PROVIDER_KINDS: tuple[str, ...] = ("anthropic", "vertex", "openai_compat", "google", "openai")
PROVIDER_NAME = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
SECRET_KEYS = frozenset({"api_key", "anthropic_api_key"})
_ENDPOINT_KINDS = frozenset({"openai_compat", "gateway"})
_SUBPROCESSORS = {
    "anthropic": "Anthropic",
    "vertex": "Google Cloud (Vertex AI)",
    "google": "Google (Gemini API)",
    "openai": "OpenAI",
}


def provider_key_secret(name: str) -> str:
    return f"ai/providers/{name}/api_key"


def base_url_host(base_url: object) -> str:
    if not isinstance(base_url, str) or not base_url.strip():
        return ""
    try:
        parsed = urlparse(base_url.strip())
        host = (parsed.hostname or "").lower()
        port = parsed.port
    except ValueError:
        return ""
    return f"{host}:{port}" if host and port else host


def provider_identity(kind: str, base_url: object = None) -> str:
    if kind not in _ENDPOINT_KINDS:
        return kind
    host = base_url_host(base_url)
    return f"{kind}:{host}" if host else kind


def subprocessor_label(identity: str) -> str:
    kind, _, host = identity.partition(":")
    return host or _SUBPROCESSORS.get(kind, kind)


@dataclass(frozen=True)
class NamedProvider:
    name: str
    kind: str
    models: tuple[str, ...]
    settings: dict[str, Any]

    @property
    def identity(self) -> str:
        return provider_identity(self.kind, self.settings.get("base_url"))

    @property
    def path(self) -> str:
        return f"ai.providers.{self.name}"


def _parse(name: object, block: object) -> NamedProvider | None:
    if not isinstance(name, str) or not isinstance(block, dict):
        return None
    models = block.get("models")
    if not isinstance(models, list):
        return None
    ids = tuple(dict.fromkeys(m.strip() for m in models if isinstance(m, str) and m.strip()))
    kind = block.get("provider")
    kind = kind.strip().lower() if isinstance(kind, str) else ""
    if not ids and kind != "openai_compat":
        return None
    settings = {key: value for key, value in block.items() if key != "models" and key not in SECRET_KEYS}
    settings["provider"] = kind
    return NamedProvider(name, kind, ids, settings)


def named_providers(ai_config: dict | None) -> dict[str, NamedProvider]:
    section = (ai_config or {}).get("providers")
    if not isinstance(section, dict):
        return {}
    parsed = (_parse(name, block) for name, block in section.items())
    return {provider.name: provider for provider in parsed if provider is not None}


def compat_base_url(name: str, ai_config: object, key: str = "base_url") -> str:
    provider = named_providers(ai_config if isinstance(ai_config, dict) else {}).get(name)
    if provider is None or provider.kind != "openai_compat":
        return ""
    value = provider.settings.get(key)
    return value.strip() if isinstance(value, str) else ""


def providers_listing(model: str | None, ai_config: dict | None) -> list[NamedProvider]:
    wanted = (model or "").strip()
    if not wanted:
        return []
    return [provider for provider in named_providers(ai_config).values() if wanted in provider.models]


def serving_provider(model: str | None, ai_config: dict | None) -> NamedProvider | None:
    listing = providers_listing(model, ai_config)
    if len(listing) > 1:
        names = ", ".join(sorted(provider.name for provider in listing))
        raise ValueError(f"{model} is listed by more than one AI provider in ai.providers ({names}); keep it under one")
    return listing[0] if listing else None


def provider_status(provider: NamedProvider) -> dict[str, Any]:
    key_set: bool | None = None
    if provider.kind != "vertex":
        try:
            from src.repositories import system_secrets_repo

            key_set = bool(system_secrets_repo().has(provider_key_secret(provider.name)))
        except Exception:
            logger.warning("could not check the key of AI provider %s in the vault", provider.name, exc_info=True)
            key_set = False
    host_allowed: bool | None = None
    if provider.kind == "openai_compat":
        from src.orchestrator_security import is_llm_base_url_host_allowed

        base_url = provider.settings.get("base_url")
        host_allowed = isinstance(base_url, str) and is_llm_base_url_host_allowed(base_url)
    return {
        "provider": provider.kind,
        "models": list(provider.models),
        "subprocessor": subprocessor_label(provider.identity),
        "key_set": key_set,
        "host_allowed": host_allowed,
    }


class ProviderBoundExtractor:
    def __init__(self, inner: StructuredExtractor, name: str) -> None:
        self._inner = inner
        self.named_provider = name

    def __getattr__(self, name: str) -> Any:
        if name in ("_inner", "named_provider"):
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
        disable_thinking: bool = False,
    ) -> dict:
        with llm_context(named_provider=self.named_provider):
            return self._inner.extract_json(
                prompt,
                max_tokens,
                json_schema,
                schema_name,
                system,
                timeout_s=timeout_s,
                max_attempts=max_attempts,
                before_attempt=before_attempt,
                **({"disable_thinking": True} if disable_thinking else {}),
            )
