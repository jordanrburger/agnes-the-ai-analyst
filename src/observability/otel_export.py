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
- :class:`GuardedOtlpSpanExporter` is that inner exporter for a collector set
  in the instance: the vault headers go only where the SSRF-safe client
  allows.
"""

from __future__ import annotations

import logging
import random
import threading
import time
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
                    logger.info("otel: OTLP trace export is off")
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


#: Retryable per the OTLP/HTTP spec and the SDK's own exporter: request
#: timeout, throttling, and every server-side error.
_RETRYABLE_STATUS = frozenset({408, 429})
_MAX_ATTEMPTS = 6


class GuardedOtlpSpanExporter(SpanExporter):
    """OTLP/HTTP protobuf to a collector an admin set, through the SSRF-safe
    client: https only, public addresses only, the connection pinned to the
    address it validated, no redirects. A transient failure (a transport
    error, 408, 429 or 5xx) is retried with exponential backoff until the
    export timeout runs out, like the SDK's own exporter; a refusal by the
    egress guard never is. A failure is logged by exception class or status
    code, never by message, so a header value the client refuses is never
    quoted."""

    def __init__(self, url: str, headers: dict[str, str], timeout_seconds: float) -> None:
        from src.net.ssrf_safe_client import build_client

        self._url = url
        self._headers = {**headers, "Content-Type": "application/x-protobuf"}
        self._timeout_seconds = timeout_seconds
        self._client = build_client(timeout=timeout_seconds, https_only=True, follow_redirects=False)
        self._shutdown = threading.Event()

    def export(self, spans: Sequence[Any]) -> SpanExportResult:
        import httpx
        from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans

        from src.net.ssrf_safe_client import SSRFRejected

        body = encode_spans(spans).SerializePartialToString()
        deadline = time.monotonic() + self._timeout_seconds
        failure = ""
        for attempt in range(_MAX_ATTEMPTS):
            remaining = deadline - time.monotonic()
            if remaining <= 0 or self._shutdown.is_set():
                break
            try:
                response = self._client.post(self._url, content=body, headers=self._headers, timeout=remaining)
            except SSRFRejected as exc:
                logger.warning(
                    "otel: the egress guard refused the collector (%s); dropped %d span(s)", exc.reason, len(spans)
                )
                return SpanExportResult.FAILURE
            except httpx.TransportError as exc:
                failure = type(exc).__name__
            except Exception as exc:  # noqa: BLE001 - see the class docstring
                logger.warning("otel: exporting %d span(s) failed: %s", len(spans), type(exc).__name__)
                return SpanExportResult.FAILURE
            else:
                status = response.status_code
                if 200 <= status < 300:
                    return SpanExportResult.SUCCESS
                failure = str(status)
                if status not in _RETRYABLE_STATUS and not 500 <= status <= 599:
                    break
            backoff = 2**attempt * random.uniform(0.8, 1.2)
            if backoff >= deadline - time.monotonic() or self._shutdown.wait(backoff):
                break
        logger.warning("otel: exporting %d span(s) failed: %s", len(spans), failure or "timed out")
        return SpanExportResult.FAILURE

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return True

    def shutdown(self) -> None:
        self._shutdown.set()
        self._client.close()


def _shutdown_quietly(exporter: Any) -> None:
    if exporter is None:
        return
    try:
        exporter.shutdown()
    except Exception:
        logger.debug("otel: retiring the previous OTLP exporter failed", exc_info=True)
