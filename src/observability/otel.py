"""Opt-in OpenTelemetry export — LLM completions as OTLP spans.

Off by default. ``observability.otlp.endpoint`` in ``instance.yaml`` (the
collector's base URL, editable in ``/admin/server-config``) plus the vault
row ``otlp/headers`` (the collector's credential, ``k1=v1,k2=v2``, set through
``/api/admin/observability/otlp-headers``) turn on OTLP/HTTP trace export.
Both are read at run time, so a change reaches a running process without a
restart: the tracer provider is installed wherever the SDK is, a sampler
drops every span while no endpoint is configured (a span then costs a
non-recording stub), and the exporter re-resolves the collector on every
batch and rebuilds itself when it changed (:mod:`src.observability.otel_export`).
Nothing else changes: the log pipeline keeps carrying what it carried.

What is exported, and why it lives here:

- One span per LLM completion that transits the chat broker
  (``app/api/broker.py``) — every chat surface, every engine, because every
  byte of a session's LLM traffic goes through that one route. The span
  carries the OTel GenAI attributes (model, the four token kinds, finish
  reason) plus the Agnes labels of the call — the call context
  (``src/observability/llm_context.py``: workload, purpose, session, turn,
  job, subject) and its identity, which is ``agnes.user_id`` and the agent
  id. The user's EMAIL is deliberately not exported: it is personal data
  with no join value off-instance, where the stable id is the key.
  Prompt and completion content is exported ONLY under the instance's
  recorded content-export policy (``observability.content_export`` —
  :mod:`src.observability.content_policy`): in
  this product content routinely carries customer data, so the default is
  the same as for logs — sizes and counts, never the text. Under
  ``pseudonymized`` the text passes the instance anonymizer first. When it
  is on, the text rides two span EVENTS
  (``gen_ai.content.prompt`` / ``gen_ai.content.completion``), never span
  attributes: a collector stores attributes as one JSON object with keys in
  alphabetical order, and a prompt that is hundreds of KiB pushes every key
  after ``gen_ai.input…`` past any preview or size cap — the answer was the
  first casualty. Events keep the attribute object small and parseable.
- One span per server-side generation wrapped in
  :func:`src.observability.llm_tracing.trace_generation` (summaries,
  extraction, semantic layer) — the same tracer, so both kinds land in one
  table and filter on one resource.

The resource (what a collector shows as the origin) defaults to
``service.name=agnes``, ``service.version=<release>``,
``deployment.environment=<AGNES_DEPLOYMENT_ENV|RELEASE_CHANNEL|unknown>`` and
``service.instance.id=<hostname:pid>`` — the same instance label the logs
carry, so one deployment is one value in both signals. The standard
``OTEL_SERVICE_NAME`` / ``OTEL_RESOURCE_ATTRIBUTES`` override any of them.

Nothing in here may break the call it observes: every accessor is
defensive, and a failure inside the instrumentation is logged and swallowed.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import socket
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _pkg_version
from typing import Any
from urllib.parse import unquote, urlsplit

from src.observability.llm_context import LlmCallContext

try:
    from opentelemetry import trace
    from opentelemetry.trace import SpanKind, StatusCode

    _OTEL_API = True
except ImportError:  # a core (CLI-only) install carries no OTel packages
    trace = None  # type: ignore[assignment]
    SpanKind = None  # type: ignore[assignment]
    StatusCode = None  # type: ignore[assignment]
    _OTEL_API = False

logger = logging.getLogger(__name__)

ENDPOINT_CONFIG_PATH = ("observability", "otlp", "endpoint")
HEADERS_SECRET_NAME = "otlp/headers"
EXPORT_TIMEOUT_SECONDS = 10.0
TRACER_NAME = "agnes"
SERVICE_NAME = "agnes"
#: Span events carrying the exchange's text when content capture is on —
#: the GenAI semantic-convention event names, each with the matching
#: ``gen_ai.prompt`` / ``gen_ai.completion`` attribute holding the messages
#: as JSON in the ``[{role, parts}]`` shape.
PROMPT_EVENT = "gen_ai.content.prompt"
COMPLETION_EVENT = "gen_ai.content.completion"

#: Per-attribute cap on exported message content. A long agent session
#: re-sends its whole history on every completion, so an uncapped input
#: attribute would grow with the conversation; a capped one still carries
#: the system prompt and the recent turns, which is what a behaviour review
#: reads. Truncation is flagged on the span (``agnes.content_truncated``).
MAX_CONTENT_CHARS = 256 * 1024

_lock = threading.Lock()
_provider: Any = None
_shared_provider: Any = None
_shared_pid: int | None = None
_retired_providers: list[Any] = []
_injected = False
_warned: set[str] = set()


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------


def _deployment_env() -> str:
    """Mirror of ``app.logging_config._deployment_env`` — kept in step so the
    trace resource and the log lines agree on the instance label."""
    for var in ("AGNES_DEPLOYMENT_ENV", "RELEASE_CHANNEL"):
        value = os.environ.get(var, "").strip()
        if value:
            return value
    return "unknown"


def _app_version() -> str:
    try:
        return _pkg_version("agnes-the-ai-analyst")
    except PackageNotFoundError:
        return "0.0.0+dev"


def _build_resource(role: str | None) -> Any:
    from opentelemetry.sdk.resources import OTELResourceDetector, Resource

    defaults: dict[str, Any] = {
        "service.name": SERVICE_NAME,
        "service.version": _app_version(),
        "service.instance.id": f"{socket.gethostname()}:{os.getpid()}",
        "deployment.environment": _deployment_env(),
    }
    if role:
        defaults["agnes.role"] = role
    # The operator's own OTEL_SERVICE_NAME / OTEL_RESOURCE_ATTRIBUTES win over
    # the defaults — a deployment that already labels itself keeps its label.
    try:
        env_attrs = dict(OTELResourceDetector().detect().attributes)
    except Exception:  # noqa: BLE001 - a malformed env value costs the override, not the export
        env_attrs = {}
    return Resource.create({**defaults, **env_attrs})


def _warn_once(key: str, message: str, *args: Any) -> None:
    if key in _warned:
        return
    _warned.add(key)
    logger.warning(message, *args)


def _config_endpoint() -> str | None:
    """``observability.otlp.endpoint`` as written (``""`` when unset), or
    ``None`` when the config cannot be read."""
    try:
        from app.instance_config import get_value

        return str(get_value(*ENDPOINT_CONFIG_PATH, default="") or "")
    except Exception:  # noqa: BLE001 - unreadable config means export is off, never a failed call
        _warn_once(
            "endpoint_unreadable", "otel: could not read %s; trace export is off", ".".join(ENDPOINT_CONFIG_PATH)
        )
        return None


def _vault_headers() -> str | None:
    """The ``otlp/headers`` row, or ``None`` when there is none. Raises when a
    row exists but does not decrypt: the repository answers that with ``None``
    too, and it must not read as "no credential configured"."""
    from src.repositories import system_secrets_repo

    repo = system_secrets_repo()
    value = repo.get(HEADERS_SECRET_NAME)
    if value is None and repo.has(HEADERS_SECRET_NAME):
        raise RuntimeError("the vault row does not decrypt")
    return value


def endpoint_refusal(url: str, *, pinned: bool = False) -> str | None:
    try:
        parts = urlsplit(url)
        host = parts.hostname
        _ = parts.port
    except ValueError:
        return "is not a valid URL"
    schemes = ("https", "http") if pinned else ("https",)
    if parts.scheme not in schemes or not host:
        return "must be an http(s) URL with a host" if pinned else "must be an https URL with a host"
    if parts.username is not None or parts.password is not None:
        return "must not carry credentials; the auth headers are a vault secret"
    if "?" in url or "#" in url:
        return "must not carry a query or a fragment; /v1/traces is appended to its path"
    return None


def _endpoint_setting() -> str | None:
    raw = _config_endpoint()
    return None if raw is None else raw.strip().rstrip("/")


def endpoint_pinned(endpoint: str) -> bool:
    from src.orchestrator_security import get_config_endpoint_locks, normalize_endpoint

    pin = get_config_endpoint_locks().get(ENDPOINT_CONFIG_PATH)
    if not pin:
        return False
    return normalize_endpoint(pin) == normalize_endpoint(endpoint)


def instance_endpoint_refusal(endpoint: str) -> str | None:
    refusal = endpoint_refusal(endpoint)
    if refusal is None or not endpoint_pinned(endpoint):
        return refusal
    return endpoint_refusal(endpoint, pinned=True)


def configured_endpoint() -> str | None:
    """The instance's collector BASE URL (``/v1/<signal>`` is appended per
    signal), or ``None`` when it is unset, unreadable or refused."""
    endpoint = _endpoint_setting()
    if not endpoint:
        return None
    if instance_endpoint_refusal(endpoint) is not None:
        _warn_once("endpoint_invalid", "otel: %s is refused; trace export is off", ".".join(ENDPOINT_CONFIG_PATH))
        return None
    return endpoint


def configured_headers() -> dict[str, str] | None:
    """The collector's auth headers from the vault: ``{}`` when there is no
    row, ``None`` when a row exists but cannot be read, holds no header, or
    is not a safe header set. ``None`` stops the export rather than sending it without the
    credential the operator configured. Never raises."""
    try:
        raw = _vault_headers()
    except Exception:  # noqa: BLE001 - an unreadable vault stops the export, never a failed call
        _warn_once(
            "headers_unreadable", "otel: could not read the %s vault row; trace export is paused", HEADERS_SECRET_NAME
        )
        return None
    if raw is None:
        return {}
    from src.artifacts.usage_telemetry import InvalidHeaders, validate_headers

    headers = parse_otlp_headers(raw)
    try:
        if not headers:
            raise InvalidHeaders()
        validate_headers(headers)
    except InvalidHeaders:
        _warn_once(
            "headers_invalid",
            "otel: the %s vault row is not a valid header set; trace export is paused",
            HEADERS_SECRET_NAME,
        )
        return None
    return headers


@dataclass(frozen=True)
class ExportTarget:
    endpoint: str
    headers: tuple[tuple[str, str], ...] = field(default=(), repr=False)
    pinned: bool = False

    def guard_options(self) -> dict[str, Any]:
        if not self.pinned:
            return {"https_only": True, "private_networks": "refuse"}
        if urlsplit(self.endpoint).scheme == "http":
            return {"https_only": False, "private_networks": "require"}
        return {"https_only": True, "private_networks": "allow"}


def endpoint_configured() -> bool:
    return configured_endpoint() is not None


def parse_otlp_headers(raw: str) -> dict[str, str]:
    """``k1=v1,k2=v2`` with W3C-baggage (percent-)encoded values as a header
    dict. Blank keys are dropped so a stray trailing comma cannot blank a
    real header."""
    out: dict[str, str] = {}
    for pair in (raw or "").split(","):
        key, sep, value = pair.partition("=")
        key = key.strip()
        if not sep or not key:
            continue
        out[key] = unquote(value.strip())
    return out


def collector() -> ExportTarget | None:
    endpoint = configured_endpoint()
    if endpoint is None:
        return None
    headers = configured_headers()
    if headers is None:
        return None
    return ExportTarget(endpoint, tuple(sorted(headers.items())), endpoint_pinned(endpoint))


def _otlp_trace_exporter(target: ExportTarget) -> Any:
    from src.observability.otel_export import GuardedOtlpSpanExporter

    logger.info("otel: OTLP trace export sends to %s", urlsplit(target.endpoint).hostname)
    return GuardedOtlpSpanExporter(
        f"{target.endpoint}/v1/traces", dict(target.headers), EXPORT_TIMEOUT_SECONDS, **target.guard_options()
    )


def configure_otel(*, role: str | None = None, exporter: Any = None) -> bool:
    """Install the process-wide tracer provider. Idempotent; returns whether a
    provider is installed.

    Installed whenever the SDK is present, collector or not: whether spans
    are recorded and where they go is decided per span and per batch
    (:func:`collector`), so configuring the collector later needs no restart.
    ``exporter`` exists for tests: an injected exporter is wired through a
    synchronous processor with no endpoint gate and NOT registered as the
    global API provider, so a test never leaks a provider into the process.
    """
    global _provider, _injected, _shared_provider, _shared_pid
    with _lock:
        if _provider is not None:
            return True
        if not _OTEL_API:
            return False
        injected = exporter is not None
        if not injected and _shared_provider is not None:
            if _shared_pid == os.getpid():
                _provider = _shared_provider
                _injected = False
                return True
            _retired_providers.append(_shared_provider)
            _shared_provider = None
        try:
            from opentelemetry.sdk.trace import TracerProvider
            from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor

            if injected:
                provider = TracerProvider(resource=_build_resource(role))
                provider.add_span_processor(SimpleSpanProcessor(exporter))
            else:
                from src.observability.otel_export import ConfiguredEndpointSampler, ConfiguredSpanExporter

                provider = TracerProvider(
                    resource=_build_resource(role), sampler=ConfiguredEndpointSampler(endpoint_configured)
                )
                provider.add_span_processor(BatchSpanProcessor(ConfiguredSpanExporter(collector, _otlp_trace_exporter)))
        except ImportError:
            logger.debug("otel: the OpenTelemetry SDK is not installed; trace export stays off", exc_info=True)
            return False
        except Exception:
            logger.exception("otel: tracer provider setup failed; trace export stays off")
            return False
        _provider = provider
        _injected = injected
        if not injected:
            _shared_provider = provider
            _shared_pid = os.getpid()
            try:
                trace.set_tracer_provider(provider)
            except Exception:
                logger.debug("otel: global tracer provider already set", exc_info=True)
            logger.info(
                "otel: tracer provider installed; spans are exported while %s is set",
                ".".join(ENDPOINT_CONFIG_PATH),
                extra={"deployment_env": _deployment_env()},
            )
        return True


def is_enabled() -> bool:
    """Whether spans are exported right now: a provider is installed and a
    collector is configured (or a test injected its own exporter)."""
    return _provider is not None and (_injected or endpoint_configured())


class _NoopSpan:
    """Stand-in when the OTel API is not installed: same surface, no effect."""

    def is_recording(self) -> bool:
        return False

    def set_attribute(self, key: str, value: Any) -> None:
        return None

    def set_status(self, status: Any, description: str | None = None) -> None:
        return None

    def add_event(self, name: str, attributes: Mapping[str, Any] | None = None) -> None:
        return None

    def end(self, end_time: int | None = None) -> None:
        return None


class _NoopTracer:
    def start_span(self, name: str, **kwargs: Any) -> _NoopSpan:
        return _NoopSpan()


def tracer() -> Any:
    """The process tracer: the configured provider's, else the API's no-op
    one (a non-recording span per call), else a local stub when the OTel
    packages are absent altogether."""
    provider = _provider
    if provider is not None:
        return provider.get_tracer(TRACER_NAME, _app_version())
    if not _OTEL_API:
        return _NoopTracer()
    return trace.get_tracer(TRACER_NAME)


def shutdown_otel(timeout_ms: int = 5000) -> None:
    """Flush and drop the provider. Safe to call when export was never on."""
    global _provider, _injected
    with _lock:
        provider, _provider = _provider, None
        was_injected = _injected
        _injected = False
    if provider is None:
        return
    try:
        provider.force_flush(timeout_ms)
        if was_injected:
            provider.shutdown()
    except Exception:
        logger.debug("otel: provider shutdown failed", exc_info=True)


def session_content_withheld(session_id: str | None) -> bool:
    if not session_id:
        return False
    try:
        from src.source_access.session_audience import withheld_from_admins

        return withheld_from_admins(session_id)
    except Exception:  # noqa: BLE001
        logger.warning("otel: could not read whether a session read a Personal Knowledge Repository; withholding")
        return True


def capture_content_enabled(workload: str | None = None) -> bool:
    """Content leaves the instance only under a recorded policy
    (``observability.content_export`` — src/observability/content_policy.py:
    mode + placement + basis + approver).

    ``workload`` narrows the check to the policy's per-workload allowlist
    (spec 3.6): a completion or generation span passes its own workload so
    an operator can export ``builder`` content while keeping ``chat`` off.
    """
    from src.observability.content_policy import content_export_mode

    return content_export_mode(workload) != "off"


# ---------------------------------------------------------------------------
# Completion spans (the chat broker's one span per forwarded completion)
# ---------------------------------------------------------------------------


def _clean(attrs: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in attrs.items() if v is not None and v != ""}


def start_completion_span(
    *,
    upstream: str,
    model: str | None,
    stream: bool,
    session_id: str | None,
    ticket_scope: str | None,
    user_id: str | None = None,
    agent_id: str | None = None,
    context: LlmCallContext | None = None,
    parent_context: Any = None,
) -> Any:
    """Open the span for one brokered completion. ``upstream`` names where
    the request goes (``anthropic``, ``vertex``, ``dispatcher``); the GenAI
    ``system`` is the provider whose API shape the call speaks.

    ``context`` supplies the call's labels (workload, purpose, turn, job,
    subject); the explicit ``session_id`` / ``user_id`` / ``agent_id``
    arguments win over the context's when both are given, because the caller
    holding the ticket knows those first-hand. ``parent_context`` is the OTel
    ``Context`` to open under — the chat turn's span, which normally lives in
    another process (see :func:`remote_parent_context`).
    """
    system = "gcp.vertex_ai" if upstream == "vertex" else "anthropic"
    # The context first, the caller's own values over it — but only the ones
    # it actually has: cleaning BEFORE the merge is what keeps an absent
    # explicit argument from blanking a label the context did carry.
    attrs = {
        **(context.span_attributes() if context else {}),
        **_clean(
            {
                "gen_ai.operation.name": "chat",
                "gen_ai.system": system,
                "gen_ai.request.model": model,
                "agnes.kind": "completion",
                "agnes.upstream": upstream,
                "agnes.stream": stream,
                "agnes.session_id": session_id,
                "agnes.ticket_scope": ticket_scope,
                "agnes.user_id": user_id,
                "agnes.agent_id": agent_id,
            }
        ),
    }
    name = f"chat {model}" if model else "chat"
    return _open_span(name, attrs, parent_context=parent_context)


def _open_span(name: str, attrs: Mapping[str, Any], *, kind: Any = None, parent_context: Any = None) -> Any:
    """``tracer().start_span`` that cannot raise: a span processor that
    fails on ``on_start`` costs the span, never the LLM call it observes."""
    if not _OTEL_API:
        return _NoopSpan()
    try:
        return tracer().start_span(
            name,
            kind=kind or SpanKind.CLIENT,
            attributes=dict(attrs),
            context=parent_context,
        )
    except Exception:
        logger.debug("otel: could not open span %s", name, exc_info=True)
        return _NoopSpan()


def start_generation_span(*, provider: str, model: str, context: LlmCallContext | None = None) -> Any:
    """Open the span for one server-side generation (``trace_generation``).
    ``context`` labels it with workload / purpose / identity so a builder
    turn, an extraction and an auto-title stop looking identical."""
    attrs = {
        **(context.span_attributes() if context else {}),
        **_clean(
            {
                "gen_ai.operation.name": "chat",
                "gen_ai.system": provider,
                "gen_ai.request.model": model,
                "agnes.kind": "generation",
            }
        ),
    }
    return _open_span(f"chat {model}" if model else "chat", attrs)


def _set_cost(span: Any, cost_usd: float | None) -> None:
    """``agnes.cost_usd`` — the price the producer computed, so a collector
    never has to re-implement the price table."""
    if isinstance(cost_usd, (int, float)) and not isinstance(cost_usd, bool):
        span.set_attribute("agnes.cost_usd", float(cost_usd))


def _add_generation_content_events(span: Any, prompt_text: str | None, completion_text: str | None) -> None:
    """The two content events for a server-side generation, in the same GenAI
    message shape (``[{role, parts}]``) the completion spans use, so one
    collector query reads both. Each text goes through the policy's
    ``export_text`` and the shared per-event cap."""
    from src.observability.content_policy import export_text

    truncated = False
    for text_value, role, event_name, attribute in (
        (prompt_text, "user", PROMPT_EVENT, "gen_ai.prompt"),
        (completion_text, "assistant", COMPLETION_EVENT, "gen_ai.completion"),
    ):
        if not isinstance(text_value, str):
            continue
        exported = export_text(text_value)
        payload = json.dumps([{"role": role, "parts": [{"type": "text", "content": exported}]}], ensure_ascii=False)
        text, cut = truncate_content(payload)
        truncated = truncated or cut
        span.add_event(event_name, {attribute: text})
    if truncated:
        span.set_attribute("agnes.content_truncated", True)


def end_generation_span(
    span: Any,
    *,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    cache_read_tokens: int | None = None,
    cache_creation_tokens: int | None = None,
    cost_usd: float | None = None,
    prompt_chars: int | None = None,
    completion_chars: int | None = None,
    error_type: str | None = None,
    user_id: str | None = None,
    prompt_text: str | None = None,
    completion_text: str | None = None,
    workload: str | None = None,
    session_id: str | None = None,
) -> None:
    """Finish a generation span with the counts ``trace_generation`` collected.

    Sizes always; the TEXT only under the recorded content-export policy
    (:func:`capture_content_enabled`) and then on the same two events a
    completion span uses — a builder turn and a brokered chat turn answer
    "what did the model actually see" the same way, or neither does.
    ``workload`` is this generation's own (spec 3.6's per-workload
    allowlist) — a builder generation can carry content while a chat one
    stays silent under the same base mode."""
    try:
        if not span.is_recording():
            return
        for attr, value in (
            ("gen_ai.usage.input_tokens", input_tokens),
            ("gen_ai.usage.output_tokens", output_tokens),
            ("gen_ai.usage.cache_read_input_tokens", cache_read_tokens),
            ("gen_ai.usage.cache_creation_input_tokens", cache_creation_tokens),
            ("agnes.prompt_chars", prompt_chars),
            ("agnes.completion_chars", completion_chars),
        ):
            if isinstance(value, int) and not isinstance(value, bool):
                span.set_attribute(attr, value)
        _set_cost(span, cost_usd)
        if user_id:
            span.set_attribute("agnes.user_id", user_id)
        if capture_content_enabled(workload) and not session_content_withheld(session_id):
            _add_generation_content_events(span, prompt_text, completion_text)
        if error_type:
            span.set_attribute("error.type", error_type)
            span.set_status(StatusCode.ERROR, error_type)
        else:
            span.set_status(StatusCode.OK)
    except Exception:
        logger.debug("otel: could not finish the generation span", exc_info=True)
    finally:
        try:
            span.end()
        except Exception:  # noqa: BLE001
            pass


def set_usage_attributes(span: Any, usage: Mapping[str, Any] | None) -> None:
    """Map the broker's normalized usage shape (``parse_usage``) onto the
    GenAI usage attributes. Cache tokens are emitted separately — Anthropic
    reports ``input_tokens`` as the UNCACHED input only, so folding them in
    would undercount a cache-heavy agentic run by orders of magnitude."""
    if not usage:
        return
    mapping = {
        "input_tokens": "gen_ai.usage.input_tokens",
        "output_tokens": "gen_ai.usage.output_tokens",
        "cache_read_tokens": "gen_ai.usage.cache_read_input_tokens",
        "cache_creation_tokens": "gen_ai.usage.cache_creation_input_tokens",
    }
    for key, attr in mapping.items():
        value = usage.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            span.set_attribute(attr, value)
    model = usage.get("model")
    if model:
        span.set_attribute("gen_ai.response.model", str(model))


@dataclass
class CompletionSummary:
    """What one completion's request and response say about themselves —
    the parse both sinks need, done once.

    The span sets its attributes from this and the ledger row copies the
    same figures, so a row and a span can never disagree about the model,
    the stop reason or the sizes. Text (``prompt_json`` /
    ``completion_json``) is carried for the content EVENTS only; it is
    never written to an attribute and never leaves the process unless
    content capture is on.
    """

    model: str | None = None
    stop_reason: str | None = None
    prompt_chars: int | None = None
    completion_chars: int | None = None
    prompt_json: str | None = None
    completion_json: str | None = None
    stream_complete: bool | None = None
    response_bytes: int | None = None
    stream_error_type: str | None = None
    stream_error_message: str | None = None
    response_provenance: dict[str, Any] | None = None


def describe_completion(
    *,
    request_body: bytes | None,
    response_body: bytes | None,
    content_type: str,
    response_truncated: bool = False,
    capture_response_metadata: bool = False,
) -> CompletionSummary:
    """Parse one completion exchange into a :class:`CompletionSummary`.

    Pure and total: a malformed body, a half-written stream or a body far
    past the mirror cap yields a summary with fewer fields set, never an
    exception — the response has already been (or is being) delivered.
    """
    out = CompletionSummary()
    try:
        if response_body is not None:
            # A completion the client walked away from (or that never got
            # past the headers) leaves an empty or partial body: no usage,
            # no answer. Say so, so an analysis can tell a turn the model
            # never finished from one it did — the two look the same
            # otherwise, and a burst of them is a broken engine, not a gap
            # in the export.
            out.response_bytes = len(response_body)
        if response_body is not None and not response_truncated:
            summary = summarize_completion(
                response_body, content_type, capture_response_metadata=capture_response_metadata
            )
            out.response_provenance = summary.get("response_provenance")
            out.model = summary.get("model")
            out.stop_reason = summary.get("stop_reason")
            if "text/event-stream" in (content_type or "").lower():
                out.stream_complete = bool(summary.get("stop_reason"))
                out.stream_error_type = summary.get("error_type")
                out.stream_error_message = summary.get("error_message")
            if summary.get("blocks") is not None:
                out.completion_json = json.dumps(
                    [{"role": "assistant", "parts": _parts_from_content(summary["blocks"])}], ensure_ascii=False
                )
                out.completion_chars = len(out.completion_json)
        if request_body is not None:
            out.prompt_json = json.dumps(input_messages_from_request(request_body), ensure_ascii=False)
            out.prompt_chars = len(out.prompt_json)
    except Exception:
        logger.debug("otel: could not describe the completion", exc_info=True)
    return out


def end_completion_span(
    span: Any,
    *,
    status_code: int | None = None,
    usage: Mapping[str, Any] | None = None,
    request_body: bytes | None = None,
    response_body: bytes | None = None,
    content_type: str = "",
    error: BaseException | None = None,
    response_truncated: bool = False,
    cost_usd: float | None = None,
    summary: CompletionSummary | None = None,
    workload: str | None = None,
    upstream_error_type: str | None = None,
    session_id: str | None = None,
) -> None:
    """Finish a completion span with whatever the forward produced. Never
    raises — the response has already been (or is being) delivered.

    ``upstream_error_type`` is the provider's own classification of a refusal
    (``overloaded_error``), read by the broker from the error envelope and
    shared with its ``llm_calls`` row, so the span's ``error.type`` and the
    ledger's ``error_type`` say the same thing for the same call. Absent, a
    failing status falls back to the status code, as before.

    ``summary`` is the parse the caller already did (the broker describes
    the exchange once and builds its ledger row from the same object); when
    it is absent the parse happens here — but only after the non-recording
    early return, so an instance with export off still pays nothing.

    ``workload`` is this completion's own (the call context's — ``chat`` for
    an ordinary turn, ``agent_api`` for an agent-bound one): the content
    events below obey the policy's per-workload allowlist (spec 3.6), not
    just its base mode.
    """
    try:
        if not span.is_recording():
            return
        described = summary or describe_completion(
            request_body=request_body,
            response_body=response_body,
            content_type=content_type,
            response_truncated=response_truncated,
        )
        if status_code is not None:
            span.set_attribute("http.response.status_code", int(status_code))
        set_usage_attributes(span, usage)
        _set_cost(span, cost_usd)
        if described.response_bytes is not None:
            span.set_attribute("agnes.response_bytes", described.response_bytes)
        if described.stream_complete is not None:
            span.set_attribute("agnes.stream_complete", described.stream_complete)
        if described.model and not (usage and usage.get("model")):
            span.set_attribute("gen_ai.response.model", str(described.model))
        if described.stop_reason:
            span.set_attribute("gen_ai.response.finish_reasons", [str(described.stop_reason)])
        if response_truncated:
            span.set_attribute("agnes.response_truncated", True)
        if described.prompt_chars is not None:
            span.set_attribute("agnes.prompt_chars", described.prompt_chars)
        if described.completion_chars is not None:
            span.set_attribute("agnes.completion_chars", described.completion_chars)
        if capture_content_enabled(workload) and not session_content_withheld(session_id):
            # Content goes on EVENTS (see the module docstring): the span's
            # attribute object stays small and parseable however long the
            # conversation is, and each side of the exchange is its own
            # record a collector can map, cap or drop independently.
            # Every text passes the policy's ``export_text`` first: under
            # ``pseudonymized`` that is the instance anonymizer, and a
            # pseudonymisation that cannot run withholds the text rather than
            # falling back to the raw exchange.
            from src.observability.content_policy import export_text

            truncated = False
            if described.prompt_json is not None:
                text, cut = truncate_content(export_text(described.prompt_json))
                truncated = truncated or cut
                span.add_event(PROMPT_EVENT, {"gen_ai.prompt": text})
            if described.completion_json is not None:
                text, cut = truncate_content(export_text(described.completion_json))
                truncated = truncated or cut
                span.add_event(COMPLETION_EVENT, {"gen_ai.completion": text})
            if truncated:
                span.set_attribute("agnes.content_truncated", True)
        if error is not None:
            span.set_attribute("error.type", type(error).__name__)
            span.set_status(StatusCode.ERROR, str(error)[:200])
        elif status_code is not None and status_code >= 400:
            span.set_attribute("error.type", upstream_error_type or str(status_code))
            span.set_status(StatusCode.ERROR, f"upstream {status_code}")
        elif described.stream_error_type is not None:
            span.set_attribute("error.type", described.stream_error_type)
            span.set_status(StatusCode.ERROR, "upstream stream error")
        else:
            span.set_status(StatusCode.OK)
    except Exception:
        logger.debug("otel: could not finish the completion span", exc_info=True)
    finally:
        try:
            span.end()
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------------------
# Span identity — the ids a ledger row carries, and the parent a span in
# another process can be opened under
# ---------------------------------------------------------------------------


def span_ids(span: Any) -> tuple[str | None, str | None]:
    """``(trace_id, span_id)`` as lowercase hex for a recording span — the
    ids a ledger row stores so it can be joined to the exported span.
    ``(None, None)`` for a non-recording span (export off) or any failure."""
    try:
        if not span.is_recording():
            return None, None
        sc = span.get_span_context()
        return format(sc.trace_id, "032x"), format(sc.span_id, "016x")
    except Exception:  # noqa: BLE001 - see the module docstring
        return None, None


def remote_parent_context(trace_id_hex: str | None, span_id_hex: str | None) -> Any:
    """An OTel ``Context`` whose current span is a remote, sampled
    ``NonRecordingSpan`` — the parent a completion span opens under when the
    turn span lives in another process. ``None`` on bad input."""
    if not _OTEL_API or not trace_id_hex or not span_id_hex:
        return None
    try:
        from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags

        sc = SpanContext(
            trace_id=int(trace_id_hex, 16),
            span_id=int(span_id_hex, 16),
            is_remote=True,
            trace_flags=TraceFlags(TraceFlags.SAMPLED),
        )
        return trace.set_span_in_context(NonRecordingSpan(sc))
    except Exception:
        logger.debug("otel: could not build a remote parent context", exc_info=True)
        return None


# ---------------------------------------------------------------------------
# Content helpers — request messages and the response, in the OTel GenAI
# message shape (a list of {role, parts}) rather than provider-native JSON
# ---------------------------------------------------------------------------


def truncate_content(text: str, limit: int = MAX_CONTENT_CHARS) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[:limit] + "…[truncated]", True


def _text_of(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(_text_of(v) for v in value)
    if isinstance(value, dict):
        if value.get("type") == "text":
            return str(value.get("text", ""))
        return ""
    return "" if value is None else str(value)


def _private_tool_ids(blocks: Any) -> set[str]:
    from src.artifacts.recent_opens import is_private_history_tool

    found: set[str] = set()
    for block in blocks if isinstance(blocks, list) else []:
        if isinstance(block, dict) and block.get("type") == "tool_use" and is_private_history_tool(block.get("name")):
            found.add(str(block.get("id")))
    return found


def _parts_from_content(content: Any, private_ids: set[str] | None = None) -> list[dict[str, Any]]:
    """Anthropic content (a string or a list of typed blocks) → GenAI parts.
    Binary blocks (image/document) keep only their type; a part never
    carries bytes."""
    if isinstance(content, str):
        return [{"type": "text", "content": content}]
    private = set(private_ids or ()) | _private_tool_ids(content)
    parts: list[dict[str, Any]] = []
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind == "text":
            parts.append({"type": "text", "content": str(block.get("text", ""))})
        elif kind == "tool_use":
            call = {"type": "tool_call", "id": block.get("id"), "name": block.get("name")}
            if str(block.get("id")) not in private:
                call["arguments"] = block.get("input")
            parts.append(call)
        elif kind == "tool_result":
            response = {
                "type": "tool_call_response",
                "id": block.get("tool_use_id"),
                "is_error": bool(block.get("is_error", False)),
            }
            if str(block.get("tool_use_id")) not in private:
                response["result"] = _text_of(block.get("content"))
            parts.append(response)
        elif kind == "thinking":
            parts.append({"type": "reasoning", "content": str(block.get("thinking", ""))})
        else:
            parts.append({"type": str(kind)})
    return parts


def input_messages_from_request(raw: bytes) -> list[dict[str, Any]]:
    """The Messages-API request body → GenAI input messages, system first."""
    try:
        body = json.loads(raw)
    except (ValueError, TypeError):
        return []
    if not isinstance(body, dict):
        return []
    messages: list[dict[str, Any]] = []
    system = body.get("system")
    if system:
        messages.append({"role": "system", "parts": _parts_from_content(system)})
    history = [m for m in body.get("messages") or [] if isinstance(m, dict)]
    private: set[str] = set()
    for message in history:
        private |= _private_tool_ids(message.get("content"))
    for message in history:
        messages.append(
            {"role": str(message.get("role", "")), "parts": _parts_from_content(message.get("content"), private)}
        )
    return messages


def summarize_completion(body: bytes, content_type: str, *, capture_response_metadata: bool = False) -> dict[str, Any]:
    """``{model, stop_reason, blocks}`` from a buffered Messages-API response
    — the JSON shape, or an SSE stream re-assembled block by block. Missing
    or unparseable input yields an empty dict, never an exception."""
    try:
        if "text/event-stream" in (content_type or "").lower():
            return _summarize_sse(body, capture_response_metadata=capture_response_metadata)
        data, json_valid = _provenance_json(body) if capture_response_metadata else (json.loads(body), True)
        if not isinstance(data, dict):
            return {}
        summary: dict[str, Any] = {
            "model": data.get("model"),
            "stop_reason": data.get("stop_reason"),
            "blocks": data.get("content") if isinstance(data.get("content"), list) else [],
        }
        if capture_response_metadata:
            summary["response_provenance"] = _response_provenance(
                data.get("id"),
                data.get("model"),
                data.get("content"),
                json_valid and data.get("type") == "message" and _stop_reason_valid(data.get("stop_reason")),
            )
        return summary
    except Exception:
        logger.debug("otel: unreadable completion body", exc_info=True)
        return {}


_SSE_ERROR_TYPE_TOKEN = re.compile(r"[a-z_]{1,64}")
UNKNOWN_STREAM_ERROR_TYPE = "unknown"
RESPONSE_METADATA_MAX_BYTES = 16384
_RESPONSE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
_RESPONSE_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,127}")
_RESPONSE_METADATA_MAX_ITEMS = 32
_RESPONSE_TEXT_MAX_CHARS = 1024 * 1024


def _stop_reason_valid(value: Any) -> bool:
    return isinstance(value, str) and _SSE_ERROR_TYPE_TOKEN.fullmatch(value) is not None


def _provenance_json(body: str | bytes) -> tuple[Any, bool]:
    valid = True

    def object_pairs(pairs):
        nonlocal valid
        result = {}
        for key, value in pairs:
            if key in result:
                valid = False
            result[key] = value
        return result

    data = json.loads(body, object_pairs_hook=object_pairs)
    return data, valid


def _response_provenance(message_id: Any, model: Any, blocks: Any, response_complete: bool) -> dict[str, Any]:
    message_id = message_id if isinstance(message_id, str) and _RESPONSE_ID.fullmatch(message_id) else None
    model = model if isinstance(model, str) and _RESPONSE_MODEL.fullmatch(model) else None
    valid = bool(message_id and model and isinstance(blocks, list))
    tool_ids: list[str] = []
    text_blocks: list[dict[str, Any]] = []
    public_hash = hashlib.sha256()
    public_chars = 0
    truncated = False
    for block in blocks if isinstance(blocks, list) else []:
        if not isinstance(block, dict):
            valid = False
            continue
        kind = block.get("type")
        if kind == "tool_use":
            tool_id = block.get("id")
            if not isinstance(tool_id, str) or not _RESPONSE_ID.fullmatch(tool_id) or tool_id in tool_ids:
                valid = False
                continue
            if len(tool_ids) >= _RESPONSE_METADATA_MAX_ITEMS:
                truncated = True
            else:
                tool_ids.append(tool_id)
        elif kind == "text":
            text = block.get("text")
            if not isinstance(text, str):
                valid = False
                continue
            public_chars += len(text)
            if public_chars > _RESPONSE_TEXT_MAX_CHARS or len(text_blocks) >= _RESPONSE_METADATA_MAX_ITEMS:
                truncated = True
                continue
            try:
                encoded = text.encode("utf-8")
            except UnicodeEncodeError:
                valid = False
                continue
            public_hash.update(encoded)
            text_blocks.append({"sha256": hashlib.sha256(encoded).hexdigest(), "chars": len(text)})
        elif not isinstance(kind, str) or kind not in {"thinking", "redacted_thinking"}:
            valid = False
    metadata = {
        "provider_message_id": message_id,
        "model_response": model,
        "tool_use_ids": tool_ids,
        "public_text_blocks": text_blocks,
        "public_text_sha256": public_hash.hexdigest() if valid and not truncated else None,
        "public_text_chars": public_chars,
        "response_complete": bool(response_complete),
        "provenance_complete": bool(valid and response_complete and not truncated),
        "metadata_truncated": truncated,
    }
    if len(json.dumps(metadata, ensure_ascii=True).encode()) > RESPONSE_METADATA_MAX_BYTES:
        metadata.update(
            tool_use_ids=[],
            public_text_blocks=[],
            public_text_sha256=None,
            provenance_complete=False,
            metadata_truncated=True,
        )
    return metadata


def _bounded_stream_error_type(data: dict[str, Any]) -> str:
    error = data.get("error")
    name = error.get("type") if isinstance(error, dict) else None
    if isinstance(name, str) and _SSE_ERROR_TYPE_TOKEN.fullmatch(name):
        return name
    return UNKNOWN_STREAM_ERROR_TYPE


def sse_error_type(body: bytes) -> str | None:
    return _summarize_sse(body).get("error_type")


def sse_error_message(body: bytes) -> str | None:
    return _summarize_sse(body).get("error_message")


STREAM_ERROR_MESSAGE_MAX_CHARS = 300
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+")


def bounded_error_message(message: object) -> str | None:
    if not isinstance(message, str):
        return None
    cleaned = _CONTROL_CHARS.sub(" ", message).strip()
    return cleaned[:STREAM_ERROR_MESSAGE_MAX_CHARS] or None


def _bounded_stream_error_message(data: dict[str, Any]) -> str | None:
    error = data.get("error")
    return bounded_error_message(error.get("message") if isinstance(error, dict) else None)


def _summarize_sse(body: bytes, *, capture_response_metadata: bool = False) -> dict[str, Any]:
    parse_valid = True
    try:
        text = body.decode("utf-8", errors="strict" if capture_response_metadata else "replace")
    except UnicodeDecodeError:
        text = body.decode("utf-8", errors="replace")
        parse_valid = False
    model: str | None = None
    stop_reason: str | None = None
    blocks: dict[int, dict[str, Any]] = {}
    partial_json: dict[int, list[str]] = {}
    event_type: str | None = None
    error_type: str | None = None
    error_message: str | None = None
    message_id: Any = None
    message_starts = 0
    message_stops = 0
    stopped_blocks: set[int] = set()
    invalid_text_blocks: set[int] = set()
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            event_type = None
            continue
        if line.startswith("event:"):
            event_type = line[len("event:") :].strip()
            continue
        if not line.startswith("data:"):
            continue
        try:
            if capture_response_metadata:
                data, json_valid = _provenance_json(line[len("data:") :].strip())
                parse_valid = parse_valid and json_valid
            else:
                data = json.loads(line[len("data:") :].strip())
        except (ValueError, TypeError):
            parse_valid = False
            continue
        if not isinstance(data, dict):
            parse_valid = False
            continue
        kind = event_type or data.get("type")
        if capture_response_metadata and event_type and data.get("type") is not None and data.get("type") != event_type:
            parse_valid = False
        try:
            if kind == "message_start":
                message = data.get("message") or {}
                if capture_response_metadata:
                    message_starts += 1
                    initial_content = message.get("content", [])
                    parse_valid = (
                        parse_valid
                        and message_starts == 1
                        and message_stops == 0
                        and not blocks
                        and isinstance(initial_content, list)
                        and not initial_content
                    )
                    message_id = message.get("id") if message_starts == 1 else None
                model = message.get("model") or model
            elif kind == "content_block_start":
                index = int(data.get("index", len(blocks)))
                if capture_response_metadata:
                    parse_valid = (
                        parse_valid
                        and message_starts == 1
                        and message_stops == 0
                        and index not in blocks
                        and type(data.get("index")) is int
                        and index >= 0
                    )
                block = dict(data.get("content_block") or {})
                if block.get("type") == "text":
                    if capture_response_metadata and not isinstance(block.get("text", ""), str):
                        invalid_text_blocks.add(index)
                    block.setdefault("text", "")
                elif block.get("type") == "tool_use":
                    partial_json[index] = []
                elif block.get("type") == "thinking":
                    block.setdefault("thinking", "")
                blocks[index] = block
            elif kind == "content_block_delta":
                index = int(data.get("index", 0))
                if capture_response_metadata:
                    if index not in blocks:
                        invalid_text_blocks.add(index)
                    parse_valid = (
                        parse_valid
                        and message_starts == 1
                        and message_stops == 0
                        and index in blocks
                        and index not in stopped_blocks
                        and type(data.get("index")) is int
                    )
                delta = data.get("delta") or {}
                block = blocks.setdefault(index, {"type": "text", "text": ""})
                if delta.get("type") == "text_delta":
                    if capture_response_metadata and (
                        block.get("type") != "text" or not isinstance(delta.get("text"), str)
                    ):
                        parse_valid = False
                        invalid_text_blocks.add(index)
                    block["text"] = str(block.get("text", "")) + str(delta.get("text", ""))
                elif delta.get("type") == "input_json_delta":
                    if capture_response_metadata and (
                        block.get("type") != "tool_use" or not isinstance(delta.get("partial_json"), str)
                    ):
                        parse_valid = False
                    partial_json.setdefault(index, []).append(str(delta.get("partial_json", "")))
                elif delta.get("type") == "thinking_delta":
                    if capture_response_metadata and block.get("type") != "thinking":
                        parse_valid = False
                    block["thinking"] = str(block.get("thinking", "")) + str(delta.get("thinking", ""))
                elif capture_response_metadata:
                    parse_valid = (
                        parse_valid and delta.get("type") == "signature_delta" and block.get("type") == "thinking"
                    )
            elif kind == "message_delta":
                delta = data.get("delta") or {}
                if capture_response_metadata:
                    parse_valid = (
                        parse_valid
                        and message_starts == 1
                        and message_stops == 0
                        and (
                            not stop_reason
                            or delta.get("stop_reason") is None
                            or delta.get("stop_reason") == stop_reason
                        )
                    )
                stop_reason = delta.get("stop_reason") or stop_reason
            elif kind == "content_block_stop" and capture_response_metadata:
                stopped_index = data.get("index")
                parse_valid = (
                    parse_valid
                    and type(stopped_index) is int
                    and stopped_index in blocks
                    and stopped_index not in stopped_blocks
                    and message_stops == 0
                )
                if type(stopped_index) is int:
                    stopped_blocks.add(stopped_index)
            elif kind == "message_stop" and capture_response_metadata:
                message_stops += 1
                parse_valid = parse_valid and message_starts == message_stops == 1 and stopped_blocks == set(blocks)
            elif kind == "error":
                error_type = _bounded_stream_error_type(data)
                error_message = _bounded_stream_error_message(data)
            elif capture_response_metadata and kind != "ping":
                parse_valid = False
        except (ValueError, TypeError, AttributeError):
            parse_valid = False
            continue
    for index, chunks in partial_json.items():
        joined = "".join(chunks)
        block = blocks.get(index)
        if block is None:
            continue
        try:
            block["input"] = json.loads(joined) if joined else {}
        except ValueError:
            if capture_response_metadata:
                parse_valid = False
            block["input"] = joined
    summary: dict[str, Any] = {
        "model": model,
        "stop_reason": stop_reason,
        "blocks": [blocks[i] for i in sorted(blocks)],
        "error_type": error_type,
        "error_message": error_message,
    }
    if capture_response_metadata:
        summary["response_provenance"] = _response_provenance(
            message_id,
            model if message_starts == 1 else None,
            [blocks[index] if index not in invalid_text_blocks else {"type": "invalid"} for index in sorted(blocks)],
            parse_valid
            and message_starts == message_stops == 1
            and stopped_blocks == set(blocks)
            and not error_type
            and _stop_reason_valid(stop_reason),
        )
    return summary


# ---------------------------------------------------------------------------
# Chat turn structure — the spans a chat turn is made of
#
# One ``agnes.chat.turn`` per delivered user message, one
# ``agnes.chat.tool <tool>`` per tool call under it, and the completions the
# broker forwards for that turn parented under the same context (they are
# opened in another process — see :func:`remote_parent_context` and
# ``app/chat/turn_context.py``). Structure only: a tool's arguments and its
# result never reach a span, in this product they routinely carry customer
# data. Nothing here may cost a turn, so every call is wrapped exactly like
# the completion helpers above.
# ---------------------------------------------------------------------------


def child_context(span: Any) -> Any:
    """The OTel ``Context`` whose current span is ``span`` — the parent for a
    span opened in THIS process (the remote sibling is
    :func:`remote_parent_context`). ``None`` when there is nothing to parent
    under, which makes the child a root span rather than an error."""
    if not _OTEL_API:
        return None
    try:
        return trace.set_span_in_context(span) if span.is_recording() else None
    except Exception:  # noqa: BLE001 - see the module docstring
        return None


def start_turn_span(
    *,
    session_id: str | None,
    turn_id: str | None,
    user_id: str | None,
    agent_id: str | None,
    surface: str | None,
    workload: str | None,
) -> Any:
    """Open the span for one chat turn. Labels only — no message text."""
    attrs = _clean(
        {
            "agnes.kind": "turn",
            "agnes.session_id": session_id,
            "agnes.turn_id": turn_id,
            "agnes.user_id": user_id,
            "agnes.agent_id": agent_id,
            "agnes.surface": surface,
            "agnes.workload": workload,
        }
    )
    return _open_span("agnes.chat.turn", attrs, kind=SpanKind.INTERNAL if _OTEL_API else None)


def end_turn_span(
    span: Any,
    *,
    tool_calls: int,
    usage: Mapping[str, Any] | None = None,
    cost_usd: float | None = None,
    error_kind: str | None = None,
) -> None:
    """Finish a turn span with what the turn cost: how many tools it ran, the
    tokens it burned and the price of them. ``error_kind`` is the ``kind`` of
    the turn's error frame (``turn_idle_timeout`` and friends) — a label, not
    a message, so nothing a model or a user wrote leaks into it."""
    try:
        if not span.is_recording():
            return
        span.set_attribute("agnes.tool_calls", int(tool_calls))
        set_usage_attributes(span, usage)
        _set_cost(span, cost_usd)
        if error_kind:
            span.set_attribute("error.type", str(error_kind))
            span.set_status(StatusCode.ERROR, str(error_kind)[:200])
        else:
            span.set_status(StatusCode.OK)
    except Exception:
        logger.debug("otel: could not finish the turn span", exc_info=True)
    finally:
        try:
            span.end()
        except Exception:  # noqa: BLE001
            pass


def start_tool_span(*, tool: str | None, args_hash: str | None, parent: Any) -> Any:
    """Open the span for one tool call of a turn. ``args_hash`` is the same
    digest the ``chat.tool_call`` audit record carries — enough to tell two
    calls of one tool apart, never enough to read what they did."""
    attrs = _clean({"agnes.kind": "tool", "agnes.tool": tool, "agnes.args_hash": args_hash})
    return _open_span(
        f"agnes.chat.tool {tool}",
        attrs,
        kind=SpanKind.INTERNAL if _OTEL_API else None,
        parent_context=child_context(parent),
    )


def end_tool_span(span: Any, *, is_error: bool) -> None:
    """Finish a tool span. Whether it failed, never how."""
    try:
        if not span.is_recording():
            return
        span.set_attribute("agnes.is_error", bool(is_error))
        span.set_status(StatusCode.ERROR if is_error else StatusCode.OK)
    except Exception:
        logger.debug("otel: could not finish the tool span", exc_info=True)
    finally:
        try:
            span.end()
        except Exception:  # noqa: BLE001
            pass


def emit_feedback_span(
    *,
    session_id: str | None,
    turn_id: str | None,
    user_id: str | None,
    verdict: str | None,
    has_comment: bool,
    parent_context: Any = None,
) -> None:
    """A short span for one thumbs up/down submission (design 2026-09-08
    §3.5): ``agnes.chat.feedback`` carrying one event ``agnes.feedback``,
    opened and ended in the same call — there is nothing to time, only to
    record that it happened. ``parent_context`` is the turn's own span
    context (:func:`remote_parent_context`, read back from
    ``chat:turn:{session_id}``) when the caller resolved one; ``None`` makes
    this a root span rather than an error. No-op when export is off (the
    tracer hands back a non-recording span either way) and never raises —
    a feedback submission must land regardless of what the collector does
    with it."""
    attrs = _clean(
        {
            "agnes.kind": "feedback",
            "agnes.session_id": session_id,
            "agnes.turn_id": turn_id,
            "agnes.user_id": user_id,
            "agnes.verdict": verdict,
        }
    )
    span = _open_span(
        "agnes.chat.feedback",
        attrs,
        kind=SpanKind.INTERNAL if _OTEL_API else None,
        parent_context=parent_context,
    )
    try:
        span.add_event("agnes.feedback", {"agnes.verdict": verdict or "", "agnes.has_comment": bool(has_comment)})
        span.set_status(StatusCode.OK)
    except Exception:
        logger.debug("otel: could not record the feedback event", exc_info=True)
    finally:
        try:
            span.end()
        except Exception:  # noqa: BLE001, S110 - see the sibling span-end blocks above
            pass


def emit_finished_span(
    name: str,
    attributes: Mapping[str, Any],
    *,
    start_ns: int,
    end_ns: int,
    error: bool = False,
    link: tuple[str, str] | None = None,
) -> None:
    """Record a span for work that already finished: backdated start and end,
    a root span (never parented under whatever is current), an optional link
    to a span in another trace, and an ERROR status without a description.
    Raises on failure; the caller decides what that costs."""
    if not _OTEL_API:
        return
    from opentelemetry.context import Context
    from opentelemetry.trace import Link, SpanContext, TraceFlags

    links = []
    if link is not None:
        links.append(
            Link(
                SpanContext(
                    trace_id=int(link[0], 16),
                    span_id=int(link[1], 16),
                    is_remote=True,
                    trace_flags=TraceFlags(TraceFlags.SAMPLED),
                )
            )
        )
    span = tracer().start_span(
        name,
        kind=SpanKind.INTERNAL,
        attributes=_clean(attributes),
        context=Context(),
        start_time=start_ns,
        links=links,
    )
    span.set_status(StatusCode.ERROR if error else StatusCode.OK)
    span.end(end_time=end_ns)


__all__ = [
    "COMPLETION_EVENT",
    "ENDPOINT_CONFIG_PATH",
    "HEADERS_SECRET_NAME",
    "ExportTarget",
    "MAX_CONTENT_CHARS",
    "PROMPT_EVENT",
    "CompletionSummary",
    "capture_content_enabled",
    "child_context",
    "collector",
    "configure_otel",
    "configured_endpoint",
    "configured_headers",
    "endpoint_refusal",
    "describe_completion",
    "emit_feedback_span",
    "emit_finished_span",
    "end_completion_span",
    "end_generation_span",
    "end_tool_span",
    "end_turn_span",
    "endpoint_configured",
    "endpoint_pinned",
    "input_messages_from_request",
    "instance_endpoint_refusal",
    "is_enabled",
    "parse_otlp_headers",
    "remote_parent_context",
    "set_usage_attributes",
    "shutdown_otel",
    "span_ids",
    "sse_error_message",
    "sse_error_type",
    "start_completion_span",
    "start_generation_span",
    "start_tool_span",
    "start_turn_span",
    "summarize_completion",
    "tracer",
    "truncate_content",
]
