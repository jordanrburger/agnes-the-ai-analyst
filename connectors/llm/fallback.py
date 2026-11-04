import logging
import time
from collections.abc import Callable, Sequence
from typing import Any

from connectors.llm.base import StructuredExtractor
from connectors.llm.cascade import sum_usage, usage_snapshot
from connectors.llm.exceptions import (
    LLMModelNotFoundError,
    LLMQuotaExhaustedError,
    LLMRateLimitError,
    LLMTimeoutError,
    LLMUpstreamError,
)
from src.observability.llm_context import llm_context
from src.session_analysis.llm_model import extractor_model

logger = logging.getLogger(__name__)

FALLBACK_ERRORS: tuple[type[Exception], ...] = (
    LLMUpstreamError,
    LLMModelNotFoundError,
    LLMRateLimitError,
    LLMQuotaExhaustedError,
)
PERMANENT_ERRORS: tuple[type[Exception], ...] = (LLMModelNotFoundError, LLMQuotaExhaustedError)


class FallbackExtractor:
    last_usage: dict[str, int] | None = None

    def __init__(
        self,
        chain: StructuredExtractor,
        fallbacks: Sequence[tuple[str, Callable[[], StructuredExtractor]]],
    ) -> None:
        self._chain = chain
        self._fallbacks = list(fallbacks)
        self._built: dict[int, StructuredExtractor | None] = {}
        self._chain_failure: Exception | None = None
        self._answered = chain
        self.last_usage = None

    def __getattr__(self, name: str) -> Any:
        if name in ("_chain", "_fallbacks", "_built", "_chain_failure", "_answered"):
            raise AttributeError(name)
        return getattr(self._chain, name)

    @property
    def model(self) -> str:
        return extractor_model(self._answered)

    @property
    def _model(self) -> str:
        return extractor_model(self._answered)

    def _fallback(self, index: int) -> StructuredExtractor | None:
        if index not in self._built:
            model, build = self._fallbacks[index]
            try:
                self._built[index] = build()
            except Exception:
                logger.warning("could not build the fallback model %s; skipping it", model, exc_info=True)
                self._built[index] = None
        return self._built[index]

    def _attempt(
        self,
        extractor: StructuredExtractor,
        call: Callable[[StructuredExtractor, float | None], dict],
        timeout_s: float | None,
    ) -> dict:
        try:
            result = call(extractor, timeout_s)
        finally:
            self.last_usage = sum_usage(self.last_usage, usage_snapshot(extractor))
        self._answered = extractor
        return result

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
        self.last_usage = None
        self._answered = self._chain
        started = time.monotonic()

        def call(extractor: StructuredExtractor, remaining: float | None) -> dict:
            return extractor.extract_json(
                prompt,
                max_tokens,
                json_schema,
                schema_name,
                system,
                timeout_s=remaining,
                max_attempts=max_attempts,
                before_attempt=before_attempt,
            )

        chain_gone = self._chain_failure is not None
        failure: Exception
        if self._chain_failure is not None:
            failure = self._chain_failure
        else:
            try:
                return self._attempt(self._chain, call, timeout_s)
            except FALLBACK_ERRORS as exc:
                failure = exc
        first_failure = failure
        for index in range(len(self._fallbacks)):
            extractor = self._fallback(index)
            if extractor is None:
                continue
            remaining = None
            if timeout_s is not None:
                remaining = timeout_s - (time.monotonic() - started)
                if remaining <= 0:
                    raise LLMTimeoutError("deadline spent before the fallback model could run") from failure
            try:
                with llm_context(route_hop="fallback"):
                    result = self._attempt(extractor, call, remaining)
            except FALLBACK_ERRORS as exc:
                failure = exc
                continue
            if not chain_gone and isinstance(first_failure, PERMANENT_ERRORS):
                self._chain_failure = first_failure
            return result
        raise failure
