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


class CascadeExtractor:
    last_usage: dict[str, int] | None = None

    def __init__(self, primary: StructuredExtractor, secondary: StructuredExtractor) -> None:
        self._primary = primary
        self._secondary = secondary
        self._answered = primary
        self.last_usage = None

    def __getattr__(self, name: str) -> Any:
        if name in ("_primary", "_secondary", "_answered"):
            raise AttributeError(name)
        return getattr(self._primary, name)

    @property
    def model(self) -> str:
        return extractor_model(self._answered)

    @property
    def _model(self) -> str:
        return extractor_model(self._answered)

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
        self._answered = self._primary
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
            )
        except (LLMFormatError, LLMRefusalError):
            primary_usage = usage_snapshot(self._primary)
        except Exception:
            self.last_usage = usage_snapshot(self._primary)
            raise
        else:
            self.last_usage = usage_snapshot(self._primary)
            return result

        self.last_usage = primary_usage
        remaining = None
        if timeout_s is not None:
            remaining = timeout_s - (time.monotonic() - started)
            if remaining <= 0:
                raise LLMTimeoutError("deadline spent before the stronger model could run")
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
                )
            self._answered = self._secondary
            return answer
        finally:
            self.last_usage = sum_usage(primary_usage, usage_snapshot(self._secondary))
