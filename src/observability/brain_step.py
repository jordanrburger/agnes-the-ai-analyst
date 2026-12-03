from __future__ import annotations

import functools
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, TypeVar

from src.brain_testing.context import current_test_run
from src.observability.llm_context import current_llm_context
from src.observability.otel import _OTEL_API, _NoopSpan, _open_span

logger = logging.getLogger(__name__)

SPAN_PREFIX = "agnes.brain.step"
MAX_SUBJECT_IDS = 50
_CONTEXT_KEYS = ("agnes.session_id", "agnes.job_id", "agnes.subject_id", "agnes.workload")

F = TypeVar("F", bound=Callable[..., Any])


@dataclass(frozen=True)
class Step:
    decision: str | None = None
    reason: str | None = None
    subject_ids: Sequence[str] = ()
    counts: Mapping[str, int] = field(default_factory=dict)


def _attributes(step: str) -> dict[str, Any]:
    attrs: dict[str, Any] = {"agnes.kind": "brain_step", "agnes.brain.step": step}
    context = current_llm_context()
    if context is not None:
        attrs.update({k: v for k, v in context.span_attributes().items() if k in _CONTEXT_KEYS})
    run_id = current_test_run()
    if run_id:
        attrs["agnes.test_run_id"] = run_id
    return attrs


def _record(span: Any, described: Step) -> None:
    if described.decision:
        span.set_attribute("agnes.brain.decision", str(described.decision)[:200])
    if described.reason:
        span.set_attribute("agnes.brain.reason", str(described.reason)[:200])
    ids = [str(i) for i in described.subject_ids if i][:MAX_SUBJECT_IDS]
    if ids:
        span.set_attribute("agnes.brain.subject_ids", ids)
    for key, value in described.counts.items():
        span.set_attribute(f"agnes.brain.{key}", int(value))


def _open(step: str) -> tuple[Any, Any]:
    if not _OTEL_API:
        return _NoopSpan(), None
    try:
        from opentelemetry import context as otel_context
        from opentelemetry import trace

        span = _open_span(f"{SPAN_PREFIX} {step}", _attributes(step), kind=trace.SpanKind.INTERNAL)
        return span, otel_context.attach(trace.set_span_in_context(span))
    except Exception:
        logger.debug("brain step %s: could not open its span", step, exc_info=True)
        return _NoopSpan(), None


def _close(step: str, span: Any, token: Any, error: BaseException | None) -> None:
    try:
        if token is not None:
            from opentelemetry import context as otel_context

            otel_context.detach(token)
        if error is not None and span.is_recording():
            from opentelemetry.trace import StatusCode

            span.set_attribute("error.type", type(error).__name__)
            span.set_status(StatusCode.ERROR, type(error).__name__)
        span.end()
    except Exception:
        logger.debug("brain step %s: could not close its span", step, exc_info=True)


def brain_step(step: str, describe: Callable[..., Step]) -> Callable[[F], F]:
    def wrap(fn: F) -> F:
        @functools.wraps(fn)
        def run(*args: Any, **kwargs: Any) -> Any:
            span, token = _open(step)
            try:
                result = fn(*args, **kwargs)
            except BaseException as error:
                _close(step, span, token, error)
                raise
            try:
                if span.is_recording():
                    _record(span, describe(result, *args, **kwargs))
            except Exception:
                logger.debug("brain step %s: could not describe its outcome", step, exc_info=True)
            _close(step, span, token, None)
            return result

        return run  # type: ignore[return-value]

    return wrap
