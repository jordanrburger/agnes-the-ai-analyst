from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

from .anthropic_provider import MAX_RETRIES, AnthropicExtractor, _strict_json_schema
from .exceptions import (
    LLMError,
    LLMFormatError,
    LLMRefusalError,
    LLMTimeoutError,
    LLMTruncatedError,
    LLMUnsupportedError,
)
from .runtime import ModelSpec, as_llm_error, ledger_usage, opened_model, run_coroutine

logger = logging.getLogger(__name__)

_OUTPUT_MODES = {
    "strict": ("native",),
    "json": ("native", "json_object"),
    "auto": ("native", "json_object", "prompted"),
}


def _schema_identifier(schema_name: str) -> str:
    cleaned = re.sub(r"\W+", "_", schema_name or "").strip("_")
    return cleaned[:64] or "output"


@dataclass(frozen=True)
class _Outcome:
    output: Any
    usage: Any
    response: Any
    error: LLMError | None


def _left(deadline_at: float | None) -> float | None:
    if deadline_at is None:
        return None
    remaining = deadline_at - time.monotonic()
    if remaining <= 0:
        raise LLMTimeoutError("timeout_s budget exhausted before the request could start")
    return remaining


def _last_response(messages: list[Any]) -> Any:
    from pydantic_ai import ModelResponse

    return next((m for m in reversed(messages) if isinstance(m, ModelResponse)), None)


def _model_settings(max_tokens: int, disable_thinking: bool) -> dict:
    settings: dict = {"max_tokens": max_tokens}
    if disable_thinking:
        settings["anthropic_thinking"] = {"type": "disabled"}
    return settings


class PydanticAIExtractor(AnthropicExtractor):
    def __init__(self, spec: ModelSpec, *, structured_output: str = "strict") -> None:
        if structured_output not in _OUTPUT_MODES:
            raise ValueError(f"structured_output must be 'strict', 'json', or 'auto', got '{structured_output}'")
        self._spec = spec
        self._model = spec.wire_model
        self._provider = spec.provider
        self._base_url = spec.base_url if spec.provider == "openai_compat" else None
        self._output_modes = _OUTPUT_MODES[structured_output]
        self._TRACE_PROVIDER = spec.trace_provider

    @property
    def provider_name(self) -> str:
        return self._provider

    def _attempt_extraction(
        self,
        prompt: str,
        max_tokens: int,
        json_schema: dict,
        schema_name: str,
        attempt: int,
        system: str | None = None,
        *,
        deadline_at: float | None = None,
        disable_thinking: bool = False,
    ) -> dict:
        logger.info(
            "LLM runtime extraction attempt %d/%d, provider=%s, model=%s, schema=%s",
            attempt,
            MAX_RETRIES,
            self._provider,
            self._model,
            schema_name,
        )
        for index, mode in enumerate(self._output_modes):
            try:
                return self._extract_once(
                    prompt, max_tokens, json_schema, schema_name, system, mode, deadline_at, disable_thinking
                )
            except LLMUnsupportedError:
                if index == len(self._output_modes) - 1:
                    raise
                logger.warning(
                    "provider=%s rejected %s output for schema %s, falling back", self._provider, mode, schema_name
                )
        raise LLMUnsupportedError(f"no structured output mode left for schema {schema_name}")

    def _extract_once(
        self,
        prompt: str,
        max_tokens: int,
        json_schema: dict,
        schema_name: str,
        system: str | None,
        mode: str,
        deadline_at: float | None,
        disable_thinking: bool = False,
    ) -> dict:
        from src.observability import trace_generation

        remaining: float | None = None
        if deadline_at is not None:
            remaining = deadline_at - time.monotonic()
            if remaining <= 0:
                raise LLMTimeoutError(
                    f"timeout_s budget exhausted before the request could start for model {self._model}"
                )
        with trace_generation(provider=self._TRACE_PROVIDER, model=self._model, external_rates=True) as trace:
            trace.set_input(prompt)
            try:
                outcome = run_coroutine(
                    lambda: self._run(
                        prompt, max_tokens, json_schema, schema_name, system, mode, deadline_at, disable_thinking
                    )
                )
            except LLMError:
                raise
            except Exception as exc:
                mapped = as_llm_error(exc, self._model)
                if mapped is None:
                    raise
                raise mapped from exc
            tokens = ledger_usage(outcome.usage)
            self._add_usage(
                SimpleNamespace(
                    input_tokens=tokens["input_tokens"],
                    output_tokens=tokens["output_tokens"],
                    cache_read_input_tokens=tokens["cache_read_tokens"],
                    cache_creation_input_tokens=tokens["cache_creation_tokens"],
                )
            )
            trace.set_tokens(
                tokens["input_tokens"],
                tokens["output_tokens"],
                cache_read_tokens=tokens["cache_read_tokens"],
                cache_creation_tokens=tokens["cache_creation_tokens"],
            )
            trace.model_response = getattr(outcome.response, "model_name", None) or None
            trace.stop_reason = getattr(outcome.response, "finish_reason", None) or None
            if outcome.error is not None:
                raise outcome.error
            trace.set_output(json.dumps(outcome.output, default=str))
        if not isinstance(outcome.output, dict):
            raise LLMFormatError(f"structured output for schema {schema_name} was not a JSON object")
        return outcome.output

    async def _run(
        self,
        prompt: str,
        max_tokens: int,
        json_schema: dict,
        schema_name: str,
        system: str | None,
        mode: str,
        deadline_at: float | None,
        disable_thinking: bool = False,
    ) -> _Outcome:
        from pydantic_ai import Agent, NativeOutput, PromptedOutput, RunUsage, StructuredDict, capture_run_messages
        from pydantic_ai.exceptions import UnexpectedModelBehavior

        output_shape = StructuredDict(_strict_json_schema(json_schema), name=_schema_identifier(schema_name))
        output_type = NativeOutput(output_shape) if mode == "native" else PromptedOutput(output_shape)
        json_object = None if mode == "native" else mode == "json_object"
        async with opened_model(self._spec, timeout=_left(deadline_at), json_object_output=json_object) as model:
            agent: Agent[None, Any] = Agent(model, output_type=output_type, instructions=system or None, retries=0)
            with capture_run_messages() as messages:
                try:
                    result = await agent.run(
                        prompt,
                        model_settings=_model_settings(max_tokens, disable_thinking),
                        timeout=_left(deadline_at),
                    )
                except UnexpectedModelBehavior as exc:
                    last = _last_response(messages)
                    usage = getattr(last, "usage", None) or RunUsage()
                    reason = getattr(last, "finish_reason", None)
                    error: LLMError
                    if reason == "length":
                        error = LLMTruncatedError(f"Response truncated (max_tokens) for schema {schema_name}")
                    elif reason == "content_filter":
                        error = LLMRefusalError(f"Model declined the request for schema {schema_name}")
                    else:
                        error = LLMFormatError(f"Failed to parse the structured output for schema {schema_name}")
                    error.__cause__ = exc
                    return _Outcome(None, usage, last, error)
        response = result.response
        if getattr(response, "finish_reason", None) == "content_filter":
            return _Outcome(
                None,
                result.usage,
                response,
                LLMRefusalError(f"Model declined the request for schema {schema_name}"),
            )
        return _Outcome(result.output, result.usage, response, None)
