"""The trace export pipeline that follows the configured collector at run time.

Imported only by :func:`src.observability.otel.configure_otel`, and only when
the OpenTelemetry SDK is installed. Two pieces, both driven by callables so a
change to ``observability.otlp.endpoint`` or the ``otlp/headers`` vault row
reaches a running process without a restart:

- :class:`ConfiguredEndpointSampler` drops every span while no collector is
  configured, so an instance that exports nothing pays for a non-recording
  span only.
- :class:`ConfiguredSpanExporter` resolves the export target on every batch
  and rebuilds its inner OTLP exporter when the target changed.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Hashable, Sequence
from typing import Any

from opentelemetry.sdk.trace import sampling
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.sdk.trace.sampling import Decision, Sampler, SamplingResult

logger = logging.getLogger(__name__)


class ConfiguredEndpointSampler(Sampler):
    def __init__(self, active: Callable[[], bool], delegate: Sampler | None = None) -> None:
        self._active = active
        self._delegate = delegate if delegate is not None else sampling._get_from_env_or_default()

    def should_sample(
        self,
        parent_context: Any,
        trace_id: int,
        name: str,
        kind: Any = None,
        attributes: Any = None,
        links: Sequence[Any] | None = None,
        trace_state: Any = None,
    ) -> SamplingResult:
        try:
            active = self._active()
        except Exception:
            logger.debug("otel: could not resolve the collector; dropping the span", exc_info=True)
            active = False
        if not active:
            return SamplingResult(Decision.DROP)
        return self._delegate.should_sample(parent_context, trace_id, name, kind, attributes, links, trace_state)

    def get_description(self) -> str:
        return f"ConfiguredEndpoint{{{self._delegate.get_description()}}}"


class ConfiguredSpanExporter(SpanExporter):
    """Resolution, rebuild, send, flush and shutdown run under one lock, so a
    batch always goes to the target resolved for it and nothing is exported
    or rebuilt after shutdown."""

    def __init__(self, resolve: Callable[[], Hashable | None], build: Callable[[Any], Any]) -> None:
        self._resolve = resolve
        self._build = build
        self._lock = threading.Lock()
        self._target: Hashable | None = None
        self._inner: Any = None
        self._shut_down = False

    def export(self, spans: Sequence[Any]) -> SpanExportResult:
        with self._lock:
            if self._shut_down:
                return SpanExportResult.FAILURE
            try:
                target = self._resolve()
            except Exception:
                logger.warning("otel: could not resolve the collector; dropping %d span(s)", len(spans), exc_info=True)
                return SpanExportResult.FAILURE
            if target is None:
                if self._retire():
                    logger.info("otel: OTLP trace export is off; no collector is configured")
                return SpanExportResult.SUCCESS
            if target != self._target:
                previous, self._inner = self._inner, self._build(target)
                self._target = target
                _shutdown_quietly(previous)
            return self._inner.export(spans)

    def _retire(self) -> bool:
        previous, self._inner, self._target = self._inner, None, None
        _shutdown_quietly(previous)
        return previous is not None

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        with self._lock:
            if self._inner is None:
                return True
            return bool(self._inner.force_flush(timeout_millis))

    def shutdown(self) -> None:
        with self._lock:
            self._shut_down = True
            self._retire()


def _shutdown_quietly(exporter: Any) -> None:
    if exporter is None:
        return
    try:
        exporter.shutdown()
    except Exception:
        logger.debug("otel: retiring the previous OTLP exporter failed", exc_info=True)
