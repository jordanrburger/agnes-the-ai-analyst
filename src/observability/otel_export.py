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
- :class:`GuardedOtlpSpanExporter` is that inner exporter: the vault
  headers go only where the SSRF-safe client allows.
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

from src.net.ssrf_safe_client import PrivateNetworks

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
    client: the connection pinned to the
    address it validated, no redirects. A transient failure (a transport
    error, 408, 429 or 5xx) is retried with exponential backoff until the
    export timeout runs out, like the SDK's own exporter; a refusal by the
    egress guard never is. A failure is logged by exception class or status
    code, never by message, so a header value the client refuses is never
    quoted."""

    def __init__(
        self,
        url: str,
        headers: dict[str, str],
        timeout_seconds: float,
        *,
        https_only: bool = True,
        private_networks: PrivateNetworks = "refuse",
    ) -> None:
        from src.net.ssrf_safe_client import build_client

        self._url = url
        self._headers = {**headers, "Content-Type": "application/x-protobuf"}
        self._timeout_seconds = timeout_seconds
        self._client = build_client(
            timeout=timeout_seconds, https_only=https_only, private_networks=private_networks, follow_redirects=False
        )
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


#: The name of the span "Send test" exports, so a collector-side query can
#: tell it apart from real traffic (and drop it).
TEST_SPAN_NAME = "agnes.otlp.connection_test"


def _test_span(resource: Any) -> Any:
    from opentelemetry.sdk.trace import ReadableSpan
    from opentelemetry.sdk.util.instrumentation import InstrumentationScope
    from opentelemetry.trace import SpanContext, TraceFlags

    now = time.time_ns()
    context = SpanContext(
        trace_id=random.getrandbits(128) or 1,
        span_id=random.getrandbits(64) or 1,
        is_remote=False,
        trace_flags=TraceFlags(TraceFlags.SAMPLED),
    )
    return ReadableSpan(
        name=TEST_SPAN_NAME,
        context=context,
        resource=resource,
        attributes={"agnes.test": True},
        start_time=now,
        end_time=now,
        instrumentation_scope=InstrumentationScope("agnes"),
    )


def send_test_span(
    url: str,
    headers: dict[str, str],
    resource: Any,
    timeout_seconds: float,
    *,
    https_only: bool = True,
    private_networks: PrivateNetworks = "refuse",
) -> tuple[int | None, str | None]:
    """POST one synthetic span to ``url`` through the same SSRF-safe client
    and encoding as :class:`GuardedOtlpSpanExporter`, once, without retries,
    and say how the collector took it: ``(status_code, error)``, ``error``
    ``None`` on a 2xx that did not reject the span. A 2xx whose OTLP
    ``partial_success`` rejects it is a failure: it is the only span sent.
    The error is a status, an egress-guard reason or an exception class —
    never an exception message or the collector's own text, either of which
    could quote a header value."""
    import httpx
    from opentelemetry.exporter.otlp.proto.common.trace_encoder import encode_spans

    from src.net.ssrf_safe_client import SSRFRejected, build_client

    body = encode_spans([_test_span(resource)]).SerializePartialToString()
    with build_client(
        timeout=timeout_seconds, https_only=https_only, private_networks=private_networks, follow_redirects=False
    ) as client:
        try:
            response = client.post(url, content=body, headers={**headers, "Content-Type": "application/x-protobuf"})
        except SSRFRejected as exc:
            return None, f"refused by the egress guard: {exc.reason}"
        except httpx.TimeoutException:
            return None, "timed out"
        except Exception as exc:  # noqa: BLE001 - see the docstring
            return None, f"could not connect ({type(exc).__name__})"
    status = response.status_code
    if not 200 <= status < 300:
        return status, f"the collector answered HTTP {status}"
    if _rejected_spans(response.content):
        return status, f"the collector answered HTTP {status} but rejected the test span"
    return status, None


def _rejected_spans(body: bytes) -> int:
    """``partial_success.rejected_spans`` of an ``ExportTraceServiceResponse``;
    ``0`` for an empty or unparsable body, which a collector may send."""
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceResponse

    if not body:
        return 0
    try:
        return int(ExportTraceServiceResponse.FromString(body).partial_success.rejected_spans)
    except Exception:  # noqa: BLE001 - an unreadable body is no rejection
        return 0


def _shutdown_quietly(exporter: Any) -> None:
    if exporter is None:
        return
    try:
        exporter.shutdown()
    except Exception:
        logger.debug("otel: retiring the previous OTLP exporter failed", exc_info=True)
