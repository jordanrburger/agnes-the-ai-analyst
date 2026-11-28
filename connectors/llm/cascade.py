import threading
import time
from collections.abc import Callable
from typing import Any

from connectors.llm.base import StructuredExtractor
from connectors.llm.exceptions import LLMFormatError, LLMRefusalError, LLMTimeoutError
from src.observability.llm_context import llm_context
from src.session_analysis.llm_model import extractor_model


def usage_snapshot(extractor: Any) -> dict[str, int] | None:
    usage = getattr(extractor, "last_usage", None)
    return dict(usage) if usage else None


def sum_usage(first: dict[str, int] | None, second: dict[str, int] | None) -> dict[str, int] | None:
    if first is None and second is None:
        return None
    first = first or {}
    second = second or {}
    return {name: first.get(name, 0) + second.get(name, 0) for name in {*first, *second}}


def usage_by_model(extractor: Any) -> dict[str, dict[str, int]]:
    by_model = getattr(extractor, "last_usage_by_model", None)
    if isinstance(by_model, dict):
        return {model: dict(usage) for model, usage in by_model.items()}
    usage = usage_snapshot(extractor)
    model = extractor_model(extractor)
    return {model: usage} if usage and model else {}


def merge_usage_by_model(
    first: dict[str, dict[str, int]], second: dict[str, dict[str, int]]
) -> dict[str, dict[str, int]]:
    merged = dict(first)
    for model, usage in second.items():
        merged[model] = sum_usage(merged.get(model), usage) or {}
    return merged


class CascadeExtractor:
    def __init__(self, primary: StructuredExtractor, secondary: StructuredExtractor) -> None:
        self._primary = primary
        self._secondary = secondary
        self._call = threading.local()

    def __getattr__(self, name: str) -> Any:
        if name in ("_primary", "_secondary", "_call"):
            raise AttributeError(name)
        return getattr(self._primary, name)

    @property
    def last_usage(self) -> dict[str, int] | None:
        return getattr(self._call, "usage", None)

    @property
    def last_usage_by_model(self) -> dict[str, dict[str, int]]:
        return getattr(self._call, "usage_by_model", {})

    @property
    def escalated(self) -> bool:
        return getattr(self._call, "escalated", False)

    @property
    def model(self) -> str:
        return extractor_model(getattr(self._call, "answered", self._primary))

    @property
    def _model(self) -> str:
        return self.model

    def _settle(self, extractor: StructuredExtractor) -> None:
        call = self._call
        call.usage = sum_usage(call.usage, usage_snapshot(extractor))
        call.usage_by_model = merge_usage_by_model(call.usage_by_model, usage_by_model(extractor))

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
        call = self._call
        call.usage, call.usage_by_model, call.escalated, call.answered = None, {}, False, self._primary
        started = time.monotonic()
        try:
            result = self._primary.extract_json(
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
        except (LLMFormatError, LLMRefusalError):
            self._settle(self._primary)
        except Exception:
            self._settle(self._primary)
            raise
        else:
            self._settle(self._primary)
            return result

        remaining = None
        if timeout_s is not None:
            remaining = timeout_s - (time.monotonic() - started)
            if remaining <= 0:
                raise LLMTimeoutError("deadline spent before the stronger model could run")
        call.escalated = True
        try:
            with llm_context(route_hop="cascade"):
                answer = self._secondary.extract_json(
                    prompt,
                    max_tokens,
                    json_schema,
                    schema_name,
                    system,
                    timeout_s=remaining,
                    max_attempts=max_attempts,
                    before_attempt=before_attempt,
                    **({"disable_thinking": True} if disable_thinking else {}),
                )
            call.answered = self._secondary
            return answer
        finally:
            self._settle(self._secondary)
