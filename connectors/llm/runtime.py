from __future__ import annotations

import asyncio
import contextvars
import inspect
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, TypeVar

from .exceptions import (
    LLMAuthError,
    LLMError,
    LLMFormatError,
    LLMModelNotFoundError,
    LLMQuotaExhaustedError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUnsupportedError,
    LLMUpstreamError,
)

logger = logging.getLogger(__name__)

T = TypeVar("T")

SWITCH = "inprocess_llm_runtime"
PROVIDERS = ("anthropic", "vertex", "google", "openai", "openai_compat")
RUNTIME_ONLY_PROVIDERS = frozenset({"google", "openai"})
OPENAI_BASE_URL = "https://api.openai.com/v1"


def runtime_enabled() -> bool:
    try:
        from app.switches import switch_value

        return bool(switch_value(SWITCH))
    except Exception:
        logger.warning("could not read the %s switch, treating it as off", SWITCH, exc_info=True)
        return False


def is_gemini(model: str) -> bool:
    return model.strip().lower().startswith("gemini")


@dataclass(frozen=True)
class ModelSpec:
    provider: str
    model: str
    api_key: str | None = None
    auth_token: str | None = None
    vertex: tuple[str, str] | None = None
    base_url: str | None = None
    verify_ssl: bool = True
    region_pinned: bool = False

    @property
    def trace_provider(self) -> str:
        if self.provider == "vertex":
            return "gcp.vertex_ai"
        if self.provider == "google":
            return "gcp.gemini"
        return self.provider

    @property
    def wire_model(self) -> str:
        if self.provider == "vertex" and not is_gemini(self.model):
            from .vertex_provider import to_vertex_model_id

            return to_vertex_model_id(self.model)
        return self.model


def build_model(spec: ModelSpec, *, timeout: float | None = None, json_object_output: bool | None = None) -> Any:
    import pydantic_ai

    pydantic_ai.BANNER_ENABLED = False
    if spec.provider == "openai_compat":
        return _build_openai_compat(spec, timeout, json_object_output)
    builder = _BUILDERS.get(spec.provider)
    if builder is None:
        raise ValueError(f"Unknown LLM provider {spec.provider!r}. Supported: {', '.join(PROVIDERS)}")
    return builder(spec, timeout)


async def close_model(model: Any) -> None:
    client = getattr(model, "client", None)
    closer = getattr(getattr(client, "aio", None), "aclose", None) or getattr(client, "close", None)
    if closer is None:
        return
    try:
        result = closer()
        if inspect.isawaitable(result):
            await result
    except Exception:
        logger.debug("could not close the LLM client", exc_info=True)


@asynccontextmanager
async def opened_model(
    spec: ModelSpec, *, timeout: float | None = None, json_object_output: bool | None = None
) -> AsyncIterator[Any]:
    model = build_model(spec, timeout=timeout, json_object_output=json_object_output)
    try:
        yield model
    finally:
        await close_model(model)


def _client_options(timeout: float | None) -> dict[str, Any]:
    options: dict[str, Any] = {"max_retries": 0}
    if timeout is not None:
        options["timeout"] = timeout
    return options


def _google_http_options(timeout: float | None) -> Any:
    if timeout is None:
        return None
    from google.genai import types

    return types.HttpOptions(timeout=max(1, int(timeout * 1000)))


def _anthropic_model(model: str, client: Any) -> Any:
    from pydantic_ai.models.anthropic import AnthropicModel
    from pydantic_ai.providers.anthropic import AnthropicProvider

    return AnthropicModel(model, provider=AnthropicProvider(anthropic_client=client))


def _google_model(model: str, client: Any, *, vertex_labels: bool = False) -> Any:
    from pydantic_ai.models.google import GoogleModel
    from pydantic_ai.providers.google import GoogleProvider

    model_cls = _vertex_labelled_google_model() if vertex_labels else GoogleModel
    return model_cls(model, provider=GoogleProvider(client=client))


def _vertex_labelled_google_model() -> type:
    from pydantic_ai.models.google import GoogleModel

    from src.llm_vertex_labels import labelled_google_settings

    class VertexLabelledGoogleModel(GoogleModel):
        def prepare_request(self, model_settings: Any, model_request_parameters: Any) -> Any:
            settings, parameters = super().prepare_request(model_settings, model_request_parameters)
            return labelled_google_settings(settings), parameters

    return VertexLabelledGoogleModel


def _build_anthropic(spec: ModelSpec, timeout: float | None) -> Any:
    import anthropic

    options = _client_options(timeout)
    if spec.auth_token:
        from src.llm_client_select import OAUTH_BETA_HEADER

        client = anthropic.AsyncAnthropic(
            auth_token=spec.auth_token, default_headers=dict(OAUTH_BETA_HEADER), **options
        )
    elif spec.api_key:
        client = anthropic.AsyncAnthropic(api_key=spec.api_key, base_url=spec.base_url, **options)
    else:
        raise ValueError("The anthropic provider needs an API key")
    return _anthropic_model(spec.model, client)


def _build_vertex(spec: ModelSpec, timeout: float | None) -> Any:
    from .vertex_provider import create_async_vertex_client, vertex_region_for_model

    if spec.vertex is None or not all(spec.vertex):
        raise ValueError("The vertex provider needs a project_id and a region")
    project_id, configured_region = spec.vertex
    region = configured_region if spec.region_pinned else vertex_region_for_model(spec.model, configured_region)
    if is_gemini(spec.model):
        from google import genai

        gemini_client = genai.Client(
            vertexai=True, project=project_id, location=region, http_options=_google_http_options(timeout)
        )
        return _google_model(spec.model, gemini_client, vertex_labels=True)
    claude_client = create_async_vertex_client(project_id=project_id, region=region, **_client_options(timeout))
    return _anthropic_model(spec.wire_model, claude_client)


def _build_google(spec: ModelSpec, timeout: float | None) -> Any:
    from google import genai

    if not spec.api_key:
        raise ValueError("The google provider needs an API key")
    client = genai.Client(api_key=spec.api_key, http_options=_google_http_options(timeout))
    return _google_model(spec.model, client, vertex_labels=bool(getattr(client, "vertexai", False)))


def _build_openai(spec: ModelSpec, timeout: float | None) -> Any:
    import openai
    from pydantic_ai.models.openai import OpenAIResponsesModel
    from pydantic_ai.providers.openai import OpenAIProvider

    if not spec.api_key:
        raise ValueError("The openai provider needs an API key")
    client = openai.AsyncOpenAI(api_key=spec.api_key, base_url=OPENAI_BASE_URL, **_client_options(timeout))
    return OpenAIResponsesModel(spec.model, provider=OpenAIProvider(openai_client=client))


def _build_openai_compat(spec: ModelSpec, timeout: float | None, json_object_output: bool | None = None) -> Any:
    import openai
    from pydantic_ai.models.openai import OpenAIChatModel
    from pydantic_ai.profiles import ModelProfile
    from pydantic_ai.providers.openai import OpenAIProvider

    if not spec.base_url:
        raise ValueError("The openai_compat provider needs a base_url")
    client = openai.AsyncOpenAI(
        api_key=spec.api_key or "",
        base_url=spec.base_url,
        http_client=openai.DefaultAsyncHttpxClient(verify=spec.verify_ssl),
        **_client_options(timeout),
    )
    profile = None if json_object_output is None else ModelProfile(supports_json_object_output=json_object_output)
    return OpenAIChatModel(spec.model, provider=OpenAIProvider(openai_client=client), profile=profile)


_BUILDERS: dict[str, Callable[[ModelSpec, float | None], Any]] = {
    "anthropic": _build_anthropic,
    "vertex": _build_vertex,
    "google": _build_google,
    "openai": _build_openai,
    "openai_compat": _build_openai_compat,
}


def ledger_usage(usage: Any) -> dict[str, int]:
    total = int(getattr(usage, "input_tokens", 0) or 0)
    read = int(getattr(usage, "cache_read_tokens", 0) or 0)
    write = int(getattr(usage, "cache_write_tokens", 0) or 0)
    return {
        "input_tokens": max(total - read - write, 0),
        "output_tokens": int(getattr(usage, "output_tokens", 0) or 0),
        "cache_read_tokens": read,
        "cache_creation_tokens": write,
    }


def as_llm_error(exc: BaseException, model: str) -> LLMError | None:
    from pydantic_ai import exceptions as pex

    from .anthropic_provider import _is_quota_exhausted
    from .vertex_provider import _is_google_auth_error

    if isinstance(exc, LLMError):
        return exc
    if _is_google_auth_error(exc):
        return LLMAuthError(
            "Google ADC credentials unavailable: set GOOGLE_APPLICATION_CREDENTIALS or run on a GCP identity"
        )
    if isinstance(exc, pex.ModelQuotaExceededError):
        return LLMQuotaExhaustedError(f"provider budget exhausted: {exc}")
    if isinstance(exc, pex.ModelRateLimitError):
        return LLMRateLimitError(f"rate limited ({type(exc).__name__})")
    if isinstance(exc, pex.ModelServerError | pex.ModelUnavailableError):
        return LLMUpstreamError(f"upstream error ({type(exc).__name__})")
    if isinstance(exc, pex.ModelConnectionError | pex.RunTimedOut | TimeoutError):
        return LLMTimeoutError(f"connection error ({type(exc).__name__})")
    if isinstance(exc, pex.ModelContextWindowExceededError):
        return LLMUnsupportedError(f"request rejected by the provider: {exc}")
    if isinstance(exc, pex.ModelHTTPError):
        status = int(exc.status_code)
        if status in (401, 403):
            return LLMAuthError(f"authentication or permission denied (HTTP {status})")
        if status == 404:
            return LLMModelNotFoundError(f"model {model!r} not available for this provider/deployment: {exc}")
        if status == 429:
            return LLMRateLimitError("rate limited")
        if status >= 500:
            return LLMUpstreamError(f"upstream error (HTTP {status})")
        if _is_quota_exhausted(exc):
            return LLMQuotaExhaustedError(f"provider budget exhausted: {exc}")
        return LLMUnsupportedError(f"request rejected by the provider: {exc}")
    if isinstance(exc, pex.ModelAPIError):
        return LLMUpstreamError(f"upstream error ({type(exc).__name__})")
    if isinstance(exc, pex.UnexpectedModelBehavior):
        return LLMFormatError(f"unexpected model behaviour: {exc}")
    return None


def run_coroutine(factory: Callable[[], Awaitable[T]]) -> T:  # noqa: UP047
    async def _main() -> T:
        return await factory()

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_main())
    context = contextvars.copy_context()
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="llm-runtime") as pool:
        return pool.submit(context.run, asyncio.run, _main()).result()


__all__ = [
    "PROVIDERS",
    "RUNTIME_ONLY_PROVIDERS",
    "SWITCH",
    "ModelSpec",
    "as_llm_error",
    "build_model",
    "close_model",
    "is_gemini",
    "ledger_usage",
    "opened_model",
    "run_coroutine",
    "runtime_enabled",
]
