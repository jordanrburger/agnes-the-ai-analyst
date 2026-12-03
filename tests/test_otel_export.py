"""Opt-in OTLP trace export (``src/observability/otel.py``).

Drives the real SDK through an in-memory exporter injected into the module
(never the process-global provider, so nothing leaks between tests) and
asserts what a collector would receive: the resource's instance label, one
span per brokered completion with the GenAI attributes, one per
``trace_generation`` call, content only when opted in, and nothing at all
when the endpoint is unset.

Uses ``asyncio.run`` like ``tests/test_broker_routes.py`` — this repo does
not depend on pytest-asyncio.
"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from src.observability import otel
from src.observability.llm_tracing import trace_generation
from src.repositories import chat_session_repo, ticket_repo


@pytest.fixture
def otel_exporter(monkeypatch):
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    otel.shutdown_otel()
    monkeypatch.delenv("OTEL_RESOURCE_ATTRIBUTES", raising=False)
    monkeypatch.delenv("OTEL_SERVICE_NAME", raising=False)
    monkeypatch.setenv("AGNES_DEPLOYMENT_ENV", "agnes-test-dev")
    exporter = InMemorySpanExporter()
    assert otel.configure_otel(role="api", exporter=exporter) is True
    assert otel.is_enabled()
    yield exporter
    otel.shutdown_otel()


@pytest.fixture
def content_policy_full(monkeypatch):
    """Content export ON under a complete policy record — what an operator
    who filled in mode/placement/basis/approver gets."""
    from src.observability import content_policy

    # ``workload=None`` default: a real ``content_export_mode`` accepts one
    # too (spec 3.6's per-workload allowlist), and every producer now passes
    # its own — an unfiltered `full` here means no allowlist is configured.
    monkeypatch.setattr(content_policy, "content_export_mode", lambda workload=None: "full")
    return content_policy


@pytest.fixture
def content_policy_pseudonymized(monkeypatch):
    from src.observability import content_policy

    monkeypatch.setattr(content_policy, "content_export_mode", lambda workload=None: "pseudonymized")
    monkeypatch.setattr(content_policy, "_pseudonym_key", lambda: b"unit-test-key")
    return content_policy


@pytest.fixture
def content_policy_full_for_builder_only(monkeypatch):
    """``mode: full`` narrowed to the ``builder`` workload only (spec 3.6's
    ``workloads`` allowlist) — a `chat` completion carries no content while a
    `builder` generation does, under the very same base mode."""
    from src.observability import content_policy

    def _mode(workload=None):
        return "full" if workload in (None, "builder") else "off"

    monkeypatch.setattr(content_policy, "content_export_mode", _mode)
    return content_policy


# ---------------------------------------------------------------------------
# Lifecycle and resource
# ---------------------------------------------------------------------------


class _RecordingExporterFactory:
    """Stands in for the OTLP/HTTP exporter the runtime pipeline builds, and
    records each (endpoint, headers) it was built for."""

    def __init__(self):
        from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

        self.built: list[tuple[str, dict[str, str]]] = []
        self.exporters: list[InMemorySpanExporter] = []
        self._cls = InMemorySpanExporter

    def __call__(self, target):
        self.built.append((target.endpoint, dict(target.headers)))
        exporter = self._cls()
        self.exporters.append(exporter)
        return exporter


@pytest.fixture
def runtime_otel(monkeypatch):
    """The production pipeline (endpoint-gated sampler, per-batch resolving
    exporter) with the collector settings and the OTLP exporter swapped for
    test doubles, and the global API provider left untouched."""
    settings = {"endpoint": "", "headers": None}
    factory = _RecordingExporterFactory()
    otel.shutdown_otel()
    previous_shared = otel._shared_provider
    otel._shared_provider = None
    monkeypatch.setattr(otel, "_config_endpoint", lambda: settings["endpoint"])
    monkeypatch.setattr(otel, "_vault_headers", lambda: settings["headers"])
    monkeypatch.setattr(otel, "_otlp_trace_exporter", factory)
    monkeypatch.setattr(otel.trace, "set_tracer_provider", lambda provider: None)
    assert otel.configure_otel(role="api") is True
    yield settings, factory
    settings["endpoint"] = ""
    otel.shutdown_otel()
    fixture_provider = otel._shared_provider
    fixture_provider.shutdown()
    otel._retired_providers.append(fixture_provider)
    otel._shared_provider = previous_shared


def _flush():
    otel._provider.force_flush()


def _open_and_close(name="agnes.test"):
    span = otel.tracer().start_span(name)
    recording = span.is_recording()
    span.end()
    return recording


def _pair(target):
    return None if target is None else (target.endpoint, dict(target.headers))


def test_export_off_without_endpoint(runtime_otel):
    assert not otel.is_enabled()
    span = otel.start_completion_span(
        upstream="anthropic", model="m", stream=False, session_id="s", ticket_scope="main"
    )
    assert not span.is_recording()
    otel.end_completion_span(span, status_code=200, request_body=b"{}", response_body=b"{}")  # never raises
    _flush()
    assert runtime_otel[1].built == []


def test_configuring_the_collector_turns_export_on_without_a_restart(runtime_otel):
    settings, factory = runtime_otel
    assert not _open_and_close()

    settings["endpoint"] = "https://collector.example/otlp/base/"
    settings["headers"] = "Authorization=Bearer%20s3cr3t"
    assert otel.is_enabled()
    assert _open_and_close("agnes.first")
    _flush()
    assert factory.built == [
        ("https://collector.example/otlp/base", {"Authorization": "Bearer s3cr3t"}),
    ]
    assert [s.name for s in factory.exporters[0].get_finished_spans()] == ["agnes.first"]


def test_a_rotated_credential_rebuilds_the_exporter(runtime_otel):
    settings, factory = runtime_otel
    settings["endpoint"] = "https://collector.example"
    settings["headers"] = "Authorization=old"
    assert _open_and_close()
    _flush()
    settings["headers"] = "Authorization=new"
    assert _open_and_close("agnes.after-rotation")
    _flush()
    assert [headers for _, headers in factory.built] == [{"Authorization": "old"}, {"Authorization": "new"}]
    assert [s.name for s in factory.exporters[1].get_finished_spans()] == ["agnes.after-rotation"]


def test_an_unchanged_collector_reuses_the_exporter(runtime_otel):
    settings, factory = runtime_otel
    settings["endpoint"] = "https://collector.example"
    for _ in range(3):
        assert _open_and_close()
        _flush()
    assert len(factory.built) == 1


def test_clearing_the_endpoint_stops_export(runtime_otel):
    settings, factory = runtime_otel
    settings["endpoint"] = "https://collector.example"
    assert _open_and_close()
    _flush()
    settings["endpoint"] = ""
    assert not otel.is_enabled()
    assert not _open_and_close()
    _flush()
    assert len(factory.built) == 1
    assert len(factory.exporters[0].get_finished_spans()) == 1


_RETIRED_VARIABLES = {
    "OTEL_EXPORTER_OTLP_ENDPOINT": "https://env-collector.example",
    "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": "https://env-collector.example/v1/traces",
    "OTEL_EXPORTER_OTLP_HEADERS": "Authorization=from-env",
    "AGNES_OTEL_CAPTURE_CONTENT": "1",
}


@pytest.fixture
def retired_variables(monkeypatch):
    for name, value in _RETIRED_VARIABLES.items():
        monkeypatch.setenv(name, value)


def test_the_retired_environment_variables_turn_nothing_on(runtime_otel, retired_variables):
    _, factory = runtime_otel
    assert otel.collector() is None
    assert not otel.endpoint_configured()
    assert not otel.is_enabled()
    assert not otel.capture_content_enabled()
    assert not _open_and_close()
    _flush()
    assert factory.built == []


def test_the_retired_headers_variable_never_reaches_the_instance_collector(runtime_otel, retired_variables):
    settings, factory = runtime_otel
    settings["endpoint"] = "https://instance-collector.example"
    assert _pair(otel.collector()) == ("https://instance-collector.example", {})
    assert _open_and_close()
    _flush()
    assert factory.built == [("https://instance-collector.example", {})]

    settings["headers"] = "Authorization=from-vault"
    assert _pair(otel.collector()) == ("https://instance-collector.example", {"Authorization": "from-vault"})


def test_clearing_the_instance_endpoint_turns_export_off_despite_the_retired_variables(runtime_otel, retired_variables):
    settings, factory = runtime_otel
    settings["endpoint"] = "https://instance-collector.example"
    assert _open_and_close()
    _flush()
    settings["endpoint"] = ""
    assert not _open_and_close()
    _flush()
    assert [endpoint for endpoint, _ in factory.built] == ["https://instance-collector.example"]


@pytest.mark.parametrize(
    "endpoint",
    [
        "collector.example",
        "ftp://collector.example",
        "https://",
        "http://collector.example",
        "https://user:pass@collector.example",
        "https://collector.example/base?key=v",
        "https://collector.example/base#frag",
        "https://collector.example/base?",
        "https://collector.example/base#",
        "https://[invalid",
        "https://collector.example:99999",
        "   ",
        "/",
        None,
    ],
)
def test_an_endpoint_the_instance_cannot_send_to_is_off(runtime_otel, endpoint):
    settings, factory = runtime_otel
    settings["endpoint"] = endpoint
    assert otel.configured_endpoint() is None
    assert otel.collector() is None
    assert not otel.endpoint_configured()
    assert not otel.is_enabled()
    assert not _open_and_close()
    _flush()
    assert factory.built == []


_LOCKS_VAR = "AGNES_CONFIG_ENDPOINT_LOCKS"


@pytest.mark.parametrize(
    ("endpoint", "guard"),
    [
        ("http://collector.internal:4318", {"https_only": False, "private_networks": "require"}),
        ("https://collector.internal", {"https_only": True, "private_networks": "allow"}),
        ("http://[fd00::5]:4318", {"https_only": False, "private_networks": "require"}),
    ],
)
def test_an_endpoint_the_deployment_pins_may_be_on_a_private_network(runtime_otel, monkeypatch, endpoint, guard):
    settings, _ = runtime_otel
    monkeypatch.setenv(_LOCKS_VAR, f"observability.otlp.endpoint={endpoint}/")
    settings["endpoint"] = endpoint
    target = otel.collector()
    assert target == otel.ExportTarget(endpoint, (), pinned=True)
    assert target.guard_options() == guard
    assert otel.is_enabled()


def test_an_unpinned_endpoint_keeps_the_public_https_guard(runtime_otel):
    runtime_otel[0]["endpoint"] = "https://collector.example"
    target = otel.collector()
    assert target.pinned is False
    assert target.guard_options() == {"https_only": True, "private_networks": "refuse"}


@pytest.mark.parametrize(
    "lock",
    [
        "",
        "observability.otlp.endpoint=http://other.internal:4318",
        "support.intake_url=http://collector.internal:4318",
    ],
)
def test_cleartext_is_refused_unless_the_deployment_pins_that_endpoint(runtime_otel, monkeypatch, lock):
    monkeypatch.setenv(_LOCKS_VAR, lock)
    runtime_otel[0]["endpoint"] = "http://collector.internal:4318"
    assert otel.configured_endpoint() is None
    assert otel.collector() is None
    assert not otel.is_enabled()


@pytest.mark.parametrize(
    "endpoint",
    [
        "ftp://collector.internal",
        "http://user:pw@collector.internal",
        "http://collector.internal/base?key=v",
        "http://collector.internal/base#frag",
        "http://",
    ],
)
def test_a_pin_widens_only_the_scheme(endpoint):
    assert otel.endpoint_refusal(endpoint, pinned=True) is not None
    assert otel.endpoint_refusal("http://collector.internal:4318", pinned=True) is None
    assert otel.endpoint_refusal("http://collector.internal:4318") is not None


def test_a_pinned_target_hands_its_guard_options_to_the_client(monkeypatch):
    import httpx

    built = _mock_guarded_client(monkeypatch, lambda request: httpx.Response(200))
    exporter = otel._otlp_trace_exporter(otel.ExportTarget("http://collector.internal:4318", (), pinned=True))
    exporter.shutdown()
    assert built == [
        {
            "timeout": otel.EXPORT_TIMEOUT_SECONDS,
            "https_only": False,
            "private_networks": "require",
            "follow_redirects": False,
        }
    ]


def test_unsafe_vault_headers_are_never_sent(runtime_otel):
    settings, _ = runtime_otel
    settings["endpoint"] = "https://collector.example"
    settings["headers"] = "Authorization=secret%0D%0AX-Evil:%201"
    assert otel.collector() is None


def test_a_vault_row_with_no_header_pauses_export(runtime_otel):
    settings, _ = runtime_otel
    settings["endpoint"] = "https://collector.example"
    settings["headers"] = "Bearer tok"
    assert otel.collector() is None


def test_no_vault_row_exports_without_a_credential(runtime_otel):
    runtime_otel[0]["endpoint"] = "https://collector.example"
    assert _pair(otel.collector()) == ("https://collector.example", {})


def test_an_unreadable_vault_pauses_export_rather_than_sending_without_it(runtime_otel, monkeypatch):
    def _boom():
        raise RuntimeError("vault key missing")

    runtime_otel[0]["endpoint"] = "https://collector.example"
    monkeypatch.setattr(otel, "_vault_headers", _boom)
    assert otel.collector() is None
    assert otel.is_enabled()
    assert _open_and_close()
    _flush()
    assert runtime_otel[1].built == []


def _mock_guarded_client(monkeypatch, handler):
    import httpx

    from src.net import ssrf_safe_client

    built = []

    def _build_client(**kwargs):
        built.append(kwargs)
        return httpx.Client(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(ssrf_safe_client, "build_client", _build_client)
    return built


def _one_span():
    from opentelemetry.sdk.trace import TracerProvider

    span = TracerProvider().get_tracer("t").start_span("agnes.test")
    span.end()
    return [span]


def test_the_instance_exporter_posts_protobuf_with_the_vault_headers_through_the_guard(monkeypatch):
    import httpx
    from opentelemetry.sdk.trace.export import SpanExportResult

    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200)

    monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "Authorization=from-env")
    built = _mock_guarded_client(monkeypatch, handler)
    exporter = otel._otlp_trace_exporter(
        otel.ExportTarget("https://collector.example/base", (("Authorization", "Bearer v"),))
    )
    try:
        assert exporter.export(_one_span()) == SpanExportResult.SUCCESS
    finally:
        exporter.shutdown()
    assert built == [
        {
            "timeout": otel.EXPORT_TIMEOUT_SECONDS,
            "https_only": True,
            "private_networks": "refuse",
            "follow_redirects": False,
        }
    ]
    assert str(seen[0].url) == "https://collector.example/base/v1/traces"
    assert seen[0].headers["Authorization"] == "Bearer v"
    assert seen[0].headers["Content-Type"] == "application/x-protobuf"
    assert seen[0].content


def test_the_instance_exporter_reports_a_refusal_by_status_only(monkeypatch, caplog):
    import httpx
    from opentelemetry.sdk.trace.export import SpanExportResult

    _mock_guarded_client(monkeypatch, lambda request: httpx.Response(401, text="bad token Bearer v"))
    exporter = otel._otlp_trace_exporter(
        otel.ExportTarget("https://collector.example", (("Authorization", "Bearer v"),))
    )
    try:
        assert exporter.export(_one_span()) == SpanExportResult.FAILURE
    finally:
        exporter.shutdown()
    assert "401" in caplog.text
    assert "Bearer v" not in caplog.text


def test_the_egress_guard_refuses_a_private_collector_without_quoting_the_credential(caplog):
    from opentelemetry.sdk.trace.export import SpanExportResult

    exporter = otel._otlp_trace_exporter(
        otel.ExportTarget("https://127.0.0.1:4318", (("Authorization", "Bearer secret-v"),))
    )
    try:
        assert exporter.export(_one_span()) == SpanExportResult.FAILURE
    finally:
        exporter.shutdown()
    assert "egress guard refused" in caplog.text
    assert "secret-v" not in caplog.text


def test_the_endpoint_and_headers_resolve_from_instance_yaml_and_the_vault(e2e_env, monkeypatch):
    from cryptography.fernet import Fernet

    from app.instance_config import reset_cache
    from app.secrets import _state_dir
    from app.secrets_vault import _reset_ephemeral_key_for_tests
    from src.repositories import system_secrets_repo

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    try:
        overlay = _state_dir() / "instance.yaml"
        overlay.parent.mkdir(parents=True, exist_ok=True)
        overlay.write_text("observability:\n  otlp:\n    endpoint: https://collector.example/base\n")
        reset_cache()
        system_secrets_repo().upsert(otel.HEADERS_SECRET_NAME, "Authorization=Bearer%20abc")
        assert _pair(otel.collector()) == ("https://collector.example/base", {"Authorization": "Bearer abc"})
    finally:
        reset_cache()
        _reset_ephemeral_key_for_tests()


def test_resource_carries_the_instance_label(otel_exporter):
    span = otel.start_completion_span(
        upstream="anthropic", model="m", stream=False, session_id="s", ticket_scope="main"
    )
    otel.end_completion_span(span, status_code=200)
    (finished,) = otel_exporter.get_finished_spans()
    res = dict(finished.resource.attributes)
    assert res["service.name"] == "agnes"
    assert res["deployment.environment"] == "agnes-test-dev"
    assert res["agnes.role"] == "api"
    assert ":" in res["service.instance.id"]
    assert res["service.version"]


def test_operator_resource_attributes_win(monkeypatch):
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    otel.shutdown_otel()
    monkeypatch.setenv("AGNES_DEPLOYMENT_ENV", "from-agnes")
    monkeypatch.setenv("OTEL_RESOURCE_ATTRIBUTES", "deployment.environment=from-operator")
    monkeypatch.setenv("OTEL_SERVICE_NAME", "agnes-custom")
    exporter = InMemorySpanExporter()
    try:
        assert otel.configure_otel(exporter=exporter)
        span = otel.start_completion_span(
            upstream="anthropic", model="m", stream=False, session_id="s", ticket_scope="main"
        )
        otel.end_completion_span(span, status_code=200)
        (finished,) = exporter.get_finished_spans()
        res = dict(finished.resource.attributes)
        assert res["deployment.environment"] == "from-operator"
        assert res["service.name"] == "agnes-custom"
    finally:
        otel.shutdown_otel()


# ---------------------------------------------------------------------------
# trace_generation — server-side calls
# ---------------------------------------------------------------------------


def test_trace_generation_emits_a_span(otel_exporter):
    with trace_generation(provider="anthropic", model="claude-x", distinct_id="u1", purpose="unit") as cap:
        cap.set_input("hello")
        cap.set_tokens(10, 5, cache_read_tokens=7, cache_creation_tokens=1)
        cap.set_output("world!")
    (span,) = otel_exporter.get_finished_spans()
    attrs = dict(span.attributes)
    assert span.name == "chat claude-x"
    assert attrs["gen_ai.system"] == "anthropic"
    assert attrs["gen_ai.request.model"] == "claude-x"
    assert attrs["gen_ai.usage.input_tokens"] == 10
    assert attrs["gen_ai.usage.output_tokens"] == 5
    assert attrs["gen_ai.usage.cache_read_input_tokens"] == 7
    assert attrs["gen_ai.usage.cache_creation_input_tokens"] == 1
    assert attrs["agnes.cost_usd"] > 0  # priced here, not re-derived by a collector
    assert attrs["agnes.purpose"] == "unit"
    assert attrs["agnes.prompt_chars"] == 5
    assert attrs["agnes.completion_chars"] == 6
    assert attrs["agnes.user_id"] == "u1"
    assert attrs["agnes.kind"] == "generation"
    assert "gen_ai.input.messages" not in attrs  # sizes, never text
    assert span.events == ()
    assert span.status.status_code.name == "OK"


def test_trace_generation_marks_a_failure(otel_exporter):
    with pytest.raises(RuntimeError), trace_generation(provider="openai_compat", model="m"):
        raise RuntimeError("boom")
    (span,) = otel_exporter.get_finished_spans()
    assert span.status.status_code.name == "ERROR"
    assert dict(span.attributes)["error.type"] == "RuntimeError"


def test_a_vertex_extractor_generation_is_labelled_gcp_vertex_ai(otel_exporter):
    """``VertexExtractor`` bills through Google Cloud, not a direct
    Anthropic call — its generation span carries ``gen_ai.system=
    gcp.vertex_ai``, the same label every other Vertex call site uses
    (``src/observability/llm_tracing.py::provider_label``), never the bare
    ``"vertex"`` setting value the config resolves to."""
    from connectors.llm.vertex_provider import VertexExtractor

    with trace_generation(provider=VertexExtractor._TRACE_PROVIDER, model="claude-haiku-4-5") as cap:
        cap.set_input("hello")
        cap.set_output("world")
    (span,) = otel_exporter.get_finished_spans()
    assert dict(span.attributes)["gen_ai.system"] == "gcp.vertex_ai"


# ---------------------------------------------------------------------------
# Call context, cost and cache tokens on the spans; ids and remote parents
# ---------------------------------------------------------------------------


def test_a_completion_span_carries_the_call_context_and_never_the_email(otel_exporter):
    from src.observability.llm_context import LlmCallContext

    ctx = LlmCallContext(workload="chat", purpose="completion", turn_id="t1", user_id="u1", agent_id="a1")
    span = otel.start_completion_span(
        upstream="anthropic", model="m", stream=False, session_id="s", ticket_scope="main", context=ctx
    )
    otel.end_completion_span(span, status_code=200, cost_usd=0.125)
    (finished,) = otel_exporter.get_finished_spans()
    attrs = dict(finished.attributes)
    assert attrs["agnes.workload"] == "chat"
    assert attrs["agnes.purpose"] == "completion"
    assert attrs["agnes.turn_id"] == "t1"
    assert attrs["agnes.user_id"] == "u1"
    assert attrs["agnes.agent_id"] == "a1"
    assert attrs["agnes.cost_usd"] == 0.125
    # Identity minimisation: the id joins, the email is personal data with no
    # join value off-instance.
    assert "agnes.user_email" not in attrs


def test_an_explicit_identity_argument_wins_over_the_context(otel_exporter):
    from src.observability.llm_context import LlmCallContext

    span = otel.start_completion_span(
        upstream="anthropic",
        model="m",
        stream=False,
        session_id="explicit",
        ticket_scope="main",
        user_id="explicit-user",
        context=LlmCallContext(session_id="from-context", user_id="from-context"),
    )
    otel.end_completion_span(span, status_code=200)
    (finished,) = otel_exporter.get_finished_spans()
    attrs = dict(finished.attributes)
    assert attrs["agnes.session_id"] == "explicit"
    assert attrs["agnes.user_id"] == "explicit-user"


def test_span_ids_and_remote_parent_context(otel_exporter):
    """The ledger row stores the ids so it joins to the exported span, and a
    span opened in another process can still be the parent."""
    parent = otel.start_completion_span(
        upstream="anthropic", model="m", stream=False, session_id="s", ticket_scope="main"
    )
    trace_id, span_id = otel.span_ids(parent)
    assert trace_id and span_id and len(trace_id) == 32 and len(span_id) == 16
    int(trace_id, 16), int(span_id, 16)  # lowercase hex, parseable

    child = otel.start_completion_span(
        upstream="anthropic",
        model="m",
        stream=False,
        session_id="s",
        ticket_scope="main",
        parent_context=otel.remote_parent_context(trace_id, span_id),
    )
    otel.end_completion_span(child, status_code=200)
    otel.end_completion_span(parent, status_code=200)

    (child_finished,) = [s for s in otel_exporter.get_finished_spans() if s.parent is not None]
    assert child_finished.parent.span_id == int(span_id, 16)
    assert child_finished.context.trace_id == int(trace_id, 16)


def test_span_ids_and_remote_parent_context_degrade_quietly():
    assert otel.span_ids(otel._NoopSpan()) == (None, None)
    assert otel.remote_parent_context("zz", "yy") is None
    assert otel.remote_parent_context(None, None) is None


# ---------------------------------------------------------------------------
# Content helpers
# ---------------------------------------------------------------------------


def test_summarize_sse_reassembles_text_and_tool_use():
    events = [
        ("message_start", {"type": "message_start", "message": {"model": "claude-r", "usage": {"input_tokens": 3}}}),
        (
            "content_block_start",
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        ),
        (
            "content_block_delta",
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hello "}},
        ),
        (
            "content_block_delta",
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "world"}},
        ),
        (
            "content_block_start",
            {
                "type": "content_block_start",
                "index": 1,
                "content_block": {"type": "tool_use", "id": "tu_1", "name": "Bash", "input": {}},
            },
        ),
        (
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 1,
                "delta": {"type": "input_json_delta", "partial_json": '{"cmd": '},
            },
        ),
        (
            "content_block_delta",
            {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '"ls"}'}},
        ),
        (
            "message_delta",
            {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 9}},
        ),
    ]
    body = "".join(f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in events).encode()
    summary = otel.summarize_completion(body, "text/event-stream")
    assert summary["model"] == "claude-r"
    assert summary["stop_reason"] == "tool_use"
    assert summary["blocks"][0] == {"type": "text", "text": "Hello world"}
    assert summary["blocks"][1]["name"] == "Bash"
    assert summary["blocks"][1]["input"] == {"cmd": "ls"}


def test_summarize_sse_reads_an_in_band_error_type_and_a_bounded_message():
    body = (
        'event: message_start\ndata: {"type":"message_start","message":{"model":"m"}}\n\n'
        'event: error\ndata: {"type":"error","error":{"type":"rate_limit_error","message":"PROMPT TEXT"}}\n\n'
    ).encode()
    summary = otel.summarize_completion(body, "text/event-stream")
    assert summary["error_type"] == "rate_limit_error"
    assert summary["error_message"] == "PROMPT TEXT"
    assert otel.sse_error_type(body) == "rate_limit_error"
    assert otel.sse_error_message(body) == "PROMPT TEXT"


def test_summarize_sse_bounds_an_unshaped_error_type_and_ignores_clean_streams():
    odd = b'event: error\ndata: {"type":"error","error":{"type":"Some Prose, 42","message":"m"}}\n\n'
    assert otel.sse_error_type(odd) == "unknown"
    assert otel.sse_error_type(b'event: error\ndata: {"type":"error"}\n\n') == "unknown"
    clean = b'event: message_stop\ndata: {"type":"message_stop"}\n\n'
    assert otel.sse_error_type(clean) is None


def test_summarize_json_completion(otel_exporter):
    body = json.dumps(
        {
            "id": "msg_local_only",
            "type": "message",
            "model": "claude-j",
            "stop_reason": "end_turn",
            "content": [{"type": "text", "text": "hi"}],
        }
    ).encode()
    summary = otel.summarize_completion(body, "application/json")
    assert summary == {"model": "claude-j", "stop_reason": "end_turn", "blocks": [{"type": "text", "text": "hi"}]}
    assert otel.summarize_completion(b"not json", "application/json") == {}
    captured = otel.describe_completion(
        request_body=None, response_body=body, content_type="application/json", capture_response_metadata=True
    )
    span = otel.start_completion_span(
        upstream="anthropic", model="claude-j", stream=False, session_id=None, ticket_scope=None
    )
    otel.end_completion_span(span, status_code=200, summary=captured)
    (exported,) = otel_exporter.get_finished_spans()
    assert exported.events == ()
    attributes = json.dumps(dict(exported.attributes))
    assert "msg_local_only" not in attributes
    assert captured.response_provenance["public_text_sha256"] not in attributes
    assert "provenance" not in attributes and "public_text" not in attributes


@pytest.mark.parametrize(
    "boundary",
    ["missing", "duplicate", "malformed", "cut", "limits", "json_duplicate", "invalid_public", "initial_content"],
)
def test_response_provenance_refuses_incomplete_or_unbounded_capture(boundary):
    events = [
        ("message_start", {"type": "message_start", "message": {"id": "msg_safe", "model": "claude-opus-5-5"}}),
        (
            "content_block_start",
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": "PUBLIC_ONLY"}},
        ),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn"}}),
        ("message_stop", {"type": "message_stop"}),
    ]
    if boundary == "missing":
        events[0][1]["message"].pop("id")
    elif boundary == "initial_content":
        events[0][1]["message"]["content"] = [{"type": "text", "text": "UNCAPTURED_START_CONTENT"}]
    elif boundary == "duplicate":
        events.insert(
            1, ("message_start", {"type": "message_start", "message": {"id": "msg_other", "model": "claude-haiku-5-5"}})
        )
    elif boundary == "cut":
        events.pop()
    elif boundary == "limits":
        events[1][1]["content_block"] = {
            "type": "tool_use",
            "id": "UNTRUSTED\nCANARY" * 2000,
            "input": {"private": "NEVER_RECORD"},
        }
        for index in range(1, 40):
            events[3:3] = [
                (
                    "content_block_start",
                    {
                        "type": "content_block_start",
                        "index": index,
                        "content_block": {"type": "tool_use", "id": "toolu_" + str(index)},
                    },
                ),
                ("content_block_stop", {"type": "content_block_stop", "index": index}),
            ]
    body = b"".join(_sse(events))
    content_type = "text/event-stream"
    if boundary == "malformed":
        body = b"data: invalid JSON\n\n" + body
    elif boundary == "json_duplicate":
        content_type = "application/json"
        body = b'{"id":"msg_decoy","id":"msg_safe","type":"message","model":"claude-opus-5-5","content":[],"stop_reason":"end_turn"}'
    elif boundary == "invalid_public":
        content_type = "application/json"
        body = json.dumps(
            {
                "id": "msg_safe",
                "type": "message",
                "model": "claude-opus-5-5",
                "content": [{"type": "text", "text": "\ud800"}],
                "stop_reason": "end_turn",
            }
        ).encode()
    summary = otel.describe_completion(
        request_body=None, response_body=body, content_type=content_type, capture_response_metadata=True
    )
    metadata = summary.response_provenance
    assert metadata["provenance_complete"] is False
    assert metadata["response_complete"] is (
        boundary not in {"duplicate", "malformed", "cut", "json_duplicate", "initial_content"}
    )
    assert len(metadata["tool_use_ids"]) <= 32
    serialized = json.dumps(metadata)
    assert len(serialized.encode()) <= 16384
    assert "UNTRUSTED" not in serialized and "NEVER_RECORD" not in serialized and "PUBLIC_ONLY" not in serialized
    assert metadata["metadata_truncated"] is (boundary == "limits")
    uncaptured = otel.describe_completion(request_body=None, response_body=body, content_type=content_type)
    assert uncaptured.response_provenance is None
    assert (summary.model, summary.stop_reason, summary.completion_json) == (
        uncaptured.model,
        uncaptured.stop_reason,
        uncaptured.completion_json,
    )
    if boundary == "invalid_public":
        assert metadata["public_text_blocks"] == [] and metadata["public_text_sha256"] is None


def test_input_messages_from_request_keeps_roles_and_tool_results():
    raw = json.dumps(
        {
            "model": "m",
            "system": "Be brief.",
            "messages": [
                {"role": "user", "content": "run it"},
                {
                    "role": "assistant",
                    "content": [{"type": "tool_use", "id": "tu_1", "name": "Bash", "input": {"cmd": "ls"}}],
                },
                {
                    "role": "user",
                    "content": [
                        {"type": "tool_result", "tool_use_id": "tu_1", "content": [{"type": "text", "text": "a.txt"}]},
                        {"type": "image", "source": {"data": "AAAA"}},
                    ],
                },
            ],
        }
    ).encode()
    messages = otel.input_messages_from_request(raw)
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "user"]
    assert messages[0]["parts"] == [{"type": "text", "content": "Be brief."}]
    assert messages[2]["parts"][0] == {"type": "tool_call", "id": "tu_1", "name": "Bash", "arguments": {"cmd": "ls"}}
    assert messages[3]["parts"][0] == {"type": "tool_call_response", "id": "tu_1", "is_error": False, "result": "a.txt"}
    assert messages[3]["parts"][1] == {"type": "image"}  # bytes never travel
    assert otel.input_messages_from_request(b"garbage") == []


def test_truncate_content_flags_the_cut():
    text, cut = otel.truncate_content("x" * 10, limit=4)
    assert cut and text.startswith("xxxx") and "truncated" in text
    assert otel.truncate_content("short", limit=10) == ("short", False)


# ---------------------------------------------------------------------------
# The chat broker — one span per forwarded completion
# ---------------------------------------------------------------------------


class _FakeUpstream:
    """``httpx.AsyncClient`` stand-in: the broker's outbound client (built with
    ``timeout=`` and no transport) answers with a canned response; the test
    harness's own transport-backed client is delegated to the real class."""

    status_code = 200
    content_type = "application/json"
    body = b"{}"
    sse_chunks: list[bytes] = []
    hang_after_chunks = False
    _real_cls = httpx.AsyncClient

    def __init__(self, *a, **k):
        self._real = self._real_cls(*a, **k) if "transport" in k else None

    async def __aenter__(self):
        return await self._real.__aenter__() if self._real else self

    async def __aexit__(self, *a):
        return await self._real.__aexit__(*a) if self._real else False

    def build_request(self, method, url, *, content=None, headers=None, params=None):
        return {"method": method, "url": url, "content": content, "headers": headers, "params": params}

    async def send(self, req, stream=False):
        cls = type(self)

        class _R:
            status_code = cls.status_code
            headers = {"content-type": cls.content_type}
            content = cls.body
            text = cls.body.decode()

            def json(self):
                return json.loads(cls.body)

            async def aiter_bytes(self):
                for chunk in cls.sse_chunks:
                    yield chunk
                if cls.hang_after_chunks:
                    await asyncio.sleep(3600)

            async def aread(self):
                return cls.body

            async def aclose(self):
                return None

        return _R()

    async def aclose(self):
        return None

    def __getattr__(self, name):
        return getattr(self._real, name)


@pytest.fixture
def otel_broker(e2e_env, shared_app, monkeypatch, otel_exporter):
    import app.api.broker as broker_mod

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setattr(broker_mod.httpx, "AsyncClient", _FakeUpstream)
    _FakeUpstream.status_code = 200
    _FakeUpstream.content_type = "application/json"
    _FakeUpstream.body = b"{}"
    _FakeUpstream.sse_chunks = []
    _FakeUpstream.hang_after_chunks = False
    return shared_app


def _post(app, tok, path, body: dict):
    async def _run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            return await c.post(path, headers={"Authorization": f"Bearer {tok}"}, json=body)

    return asyncio.run(_run())


def _sse(events: list[tuple[str, dict]]) -> list[bytes]:
    return [f"event: {name}\ndata: {json.dumps(data)}\n\n".encode() for name, data in events]


def test_broker_completion_emits_one_span(otel_broker, otel_exporter):
    _FakeUpstream.body = json.dumps(
        {
            "id": "msg_1",
            "model": "claude-opus-4-7",
            "stop_reason": "end_turn",
            "content": [{"type": "text", "text": "secret answer"}],
            "usage": {
                "input_tokens": 11,
                "output_tokens": 7,
                "cache_read_input_tokens": 100,
                "cache_creation_input_tokens": 3,
            },
        }
    ).encode()
    tok = ticket_repo().mint("chat_otel_json", "main", ttl_seconds=60)

    r = _post(
        otel_broker,
        tok,
        "/api/broker/anthropic/v1/messages",
        {"model": "claude-opus-4-7", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r.status_code == 200, r.text

    (span,) = otel_exporter.get_finished_spans()
    attrs = dict(span.attributes)
    assert span.name == "chat claude-opus-4-7"
    assert span.kind.name == "CLIENT"
    assert attrs["gen_ai.operation.name"] == "chat"
    assert attrs["gen_ai.system"] == "anthropic"
    assert attrs["gen_ai.request.model"] == "claude-opus-4-7"
    assert attrs["gen_ai.response.model"] == "claude-opus-4-7"
    assert attrs["gen_ai.usage.input_tokens"] == 11
    assert attrs["gen_ai.usage.output_tokens"] == 7
    assert attrs["gen_ai.usage.cache_read_input_tokens"] == 100
    assert attrs["gen_ai.usage.cache_creation_input_tokens"] == 3
    assert tuple(attrs["gen_ai.response.finish_reasons"]) == ("end_turn",)
    assert attrs["agnes.session_id"] == "chat_otel_json"
    assert attrs["agnes.ticket_scope"] == "main"
    assert attrs["agnes.upstream"] == "anthropic"
    assert attrs["agnes.stream"] is False
    assert attrs["http.response.status_code"] == 200
    assert attrs["agnes.kind"] == "completion"
    assert span.status.status_code.name == "OK"
    # Sizes always; content stays home unless opted in — no attribute, no event.
    assert attrs["agnes.prompt_chars"] > 0 and attrs["agnes.completion_chars"] > 0
    assert "gen_ai.input.messages" not in attrs
    assert "gen_ai.output.messages" not in attrs
    assert span.events == ()
    assert "secret answer" not in json.dumps(attrs)


def test_broker_streamed_completion_with_content_and_identity(
    otel_broker, otel_exporter, content_policy_full, monkeypatch
):
    from app.chat.types import Surface

    session = chat_session_repo().create_session(user_email="otel-user@test.com", surface=Surface.WEB)
    tok = ticket_repo().mint(session.id, "llm", ttl_seconds=60)  # the engine's egress scope
    _FakeUpstream.content_type = "text/event-stream"
    _FakeUpstream.sse_chunks = _sse(
        [
            (
                "message_start",
                {
                    "type": "message_start",
                    "message": {
                        "model": "claude-stream",
                        "usage": {"input_tokens": 20, "output_tokens": 1, "cache_read_input_tokens": 50},
                    },
                },
            ),
            (
                "content_block_start",
                {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            ),
            (
                "content_block_delta",
                {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hello "}},
            ),
            (
                "content_block_delta",
                {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "world"}},
            ),
            (
                "message_delta",
                {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 4}},
            ),
        ]
    )

    r = _post(
        otel_broker,
        tok,
        "/api/broker/anthropic/v1/messages",
        {
            "model": "claude-stream",
            "stream": True,
            "system": "Be kind.",
            "messages": [{"role": "user", "content": "say hello"}],
        },
    )
    assert r.status_code == 200, r.text
    assert b"Hello " in r.content  # the stream still reaches the caller

    (span,) = otel_exporter.get_finished_spans()
    attrs = dict(span.attributes)
    assert attrs["agnes.stream"] is True
    assert attrs["agnes.stream_complete"] is True
    assert attrs["agnes.response_bytes"] > 0
    assert attrs["agnes.ticket_scope"] == "llm"
    assert attrs["agnes.session_id"] == session.id
    # Identity minimisation (spec 3.6): the session row is no longer read on
    # the span path at all, and the address never leaves the instance — this
    # session has no bound agent, so the id fields are simply absent too.
    assert "agnes.user_email" not in attrs
    assert attrs["gen_ai.response.model"] == "claude-stream"
    assert attrs["gen_ai.usage.input_tokens"] == 20
    assert attrs["gen_ai.usage.output_tokens"] == 4  # the stream's final (max) figure, not a sum
    assert attrs["gen_ai.usage.cache_read_input_tokens"] == 50
    assert tuple(attrs["gen_ai.response.finish_reasons"]) == ("end_turn",)
    # Content rides two span EVENTS, never attributes: a collector stores the
    # attribute object with keys in alphabetical order, and a long prompt
    # under `gen_ai.input…` pushed everything after it past preview caps.
    assert "gen_ai.input.messages" not in attrs and "gen_ai.output.messages" not in attrs
    events = {e.name: dict(e.attributes) for e in span.events}
    assert set(events) == {otel.PROMPT_EVENT, otel.COMPLETION_EVENT}
    inputs = json.loads(events[otel.PROMPT_EVENT]["gen_ai.prompt"])
    assert inputs[0] == {"role": "system", "parts": [{"type": "text", "content": "Be kind."}]}
    assert inputs[1]["parts"][0]["content"] == "say hello"
    outputs = json.loads(events[otel.COMPLETION_EVENT]["gen_ai.completion"])
    assert outputs == [{"role": "assistant", "parts": [{"type": "text", "content": "Hello world"}]}]
    assert attrs["agnes.prompt_chars"] == len(events[otel.PROMPT_EVENT]["gen_ai.prompt"])
    assert attrs["agnes.completion_chars"] == len(events[otel.COMPLETION_EVENT]["gen_ai.completion"])
    assert "agnes.content_truncated" not in attrs


def test_the_env_var_alone_exports_no_content(otel_broker, otel_exporter, monkeypatch):
    monkeypatch.setenv("AGNES_OTEL_CAPTURE_CONTENT", "1")
    tok = ticket_repo().mint("chat_otel_envvar", "main", ttl_seconds=60)

    r = _post(
        otel_broker,
        tok,
        "/api/broker/anthropic/v1/messages",
        {"model": "claude-x", "messages": [{"role": "user", "content": "patient Nováková"}]},
    )
    assert r.status_code == 200, r.text

    (span,) = otel_exporter.get_finished_spans()
    assert span.events == ()
    assert dict(span.attributes)["agnes.prompt_chars"] > 0
    assert "Nováková" not in json.dumps(dict(span.attributes))


def test_generation_span_carries_content_events_under_policy(otel_exporter, content_policy_pseudonymized):
    """A server-side generation (a builder turn, an extraction) exports the
    same two content events a completion does — pseudonymised, sizes intact."""
    with trace_generation(provider="anthropic", model="claude-x", purpose="agent_builder") as cap:
        cap.set_input("Hello jane@example.com")
        cap.set_output("fine")

    (span,) = otel_exporter.get_finished_spans()
    events = {e.name: dict(e.attributes) for e in span.events}
    assert set(events) == {otel.PROMPT_EVENT, otel.COMPLETION_EVENT}
    prompt = json.loads(events[otel.PROMPT_EVENT]["gen_ai.prompt"])
    assert prompt[0]["role"] == "user"
    text = prompt[0]["parts"][0]["content"]
    assert "jane@example.com" not in text and "EMAIL_" in text
    completion = json.loads(events[otel.COMPLETION_EVENT]["gen_ai.completion"])
    assert completion == [{"role": "assistant", "parts": [{"type": "text", "content": "fine"}]}]
    attrs = dict(span.attributes)
    # Sizes measure what the model saw, not what the collector got.
    assert attrs["agnes.prompt_chars"] == len("Hello jane@example.com")
    assert attrs["agnes.completion_chars"] == len("fine")
    assert "agnes.content_truncated" not in attrs


def test_generation_span_has_no_content_events_by_default(otel_exporter):
    with trace_generation(provider="anthropic", model="claude-x") as cap:
        cap.set_input("patient Nováková")
        cap.set_output("the answer")

    (span,) = otel_exporter.get_finished_spans()
    assert span.events == ()
    assert dict(span.attributes)["agnes.prompt_chars"] == len("patient Nováková")


def test_workload_allowlist_narrows_which_producer_gets_content(
    otel_broker, otel_exporter, content_policy_full_for_builder_only
):
    """``mode: full, workloads: [builder]`` (spec 3.6): the broker's completion
    span is workload `chat` by construction and carries NO content events
    under that policy, while a `builder`-labelled generation does — same base
    mode, different producers."""
    from src.observability.llm_context import llm_context

    tok = ticket_repo().mint("chat_otel_workload_gate", "main", ttl_seconds=60)
    r = _post(
        otel_broker,
        tok,
        "/api/broker/anthropic/v1/messages",
        {"model": "claude-x", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r.status_code == 200, r.text
    (completion_span,) = otel_exporter.get_finished_spans()
    assert completion_span.events == ()
    assert dict(completion_span.attributes)["agnes.prompt_chars"] > 0

    with llm_context(workload="builder"), trace_generation(provider="anthropic", model="claude-x") as cap:
        cap.set_input("draft")
        cap.set_output("patch")

    generation_span = otel_exporter.get_finished_spans()[-1]
    assert {e.name for e in generation_span.events} == {otel.PROMPT_EVENT, otel.COMPLETION_EVENT}


def test_broker_aborted_stream_is_marked_incomplete(otel_broker, otel_exporter):
    """A stream the client dropped before the model finished — only
    ``message_start`` ever arrived — carries no answer and no final usage;
    the span says so instead of looking like a silently lost export."""
    _FakeUpstream.content_type = "text/event-stream"
    _FakeUpstream.sse_chunks = _sse(
        [
            (
                "message_start",
                {"type": "message_start", "message": {"model": "m", "usage": {"input_tokens": 3, "output_tokens": 1}}},
            )
        ]
    )
    tok = ticket_repo().mint("chat_otel_abort", "main", ttl_seconds=60)

    r = _post(otel_broker, tok, "/api/broker/anthropic/v1/messages", {"model": "m", "stream": True, "messages": []})
    assert r.status_code == 200

    (span,) = otel_exporter.get_finished_spans()
    attrs = dict(span.attributes)
    assert attrs["agnes.stream_complete"] is False
    assert attrs["agnes.response_bytes"] > 0
    assert "gen_ai.response.finish_reasons" not in attrs


def test_broker_upstream_error_marks_the_span(otel_broker, otel_exporter):
    _FakeUpstream.status_code = 400
    _FakeUpstream.body = b'{"error":{"type":"invalid_request_error","message":"bad request"}}'
    tok = ticket_repo().mint("chat_otel_err", "main", ttl_seconds=60)

    r = _post(otel_broker, tok, "/api/broker/anthropic/v1/messages", {"model": "claude-x", "messages": []})
    assert r.status_code == 400

    (span,) = otel_exporter.get_finished_spans()
    attrs = dict(span.attributes)
    assert attrs["http.response.status_code"] == 400
    # The provider's own class, shared with the `llm_calls` row for this call
    # (tests/test_broker_llm_calls.py); the bare status is the fallback for a
    # body that is not the Messages API's error envelope.
    assert attrs["error.type"] == "invalid_request_error"
    assert span.status.status_code.name == "ERROR"
    assert "gen_ai.usage.input_tokens" not in attrs


def test_broker_count_tokens_is_not_a_completion(otel_broker, otel_exporter):
    _FakeUpstream.body = b'{"input_tokens": 5}'
    tok = ticket_repo().mint("chat_otel_count", "main", ttl_seconds=60)

    r = _post(otel_broker, tok, "/api/broker/anthropic/v1/messages/count_tokens", {"model": "claude-x", "messages": []})
    assert r.status_code == 200
    assert otel_exporter.get_finished_spans() == ()


def test_broker_emits_nothing_when_export_is_off(e2e_env, shared_app, monkeypatch):
    """The default: no provider, so the broker never opens a span and never
    reads the session row for a label."""
    import app.api.broker as broker_mod

    otel.shutdown_otel()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setattr(broker_mod.httpx, "AsyncClient", _FakeUpstream)
    _FakeUpstream.status_code = 200
    _FakeUpstream.content_type = "application/json"
    _FakeUpstream.body = b'{"model":"m","usage":{"input_tokens":1,"output_tokens":1}}'
    calls: list[str] = []
    monkeypatch.setattr(broker_mod, "_start_otel_completion_span", lambda **kw: calls.append("opened"))
    tok = ticket_repo().mint("chat_otel_off", "main", ttl_seconds=60)

    r = _post(shared_app, tok, "/api/broker/anthropic/v1/messages", {"model": "m", "messages": []})
    assert r.status_code == 200
    assert calls == []


# ---------------------------------------------------------------------------
# Failure isolation — instrumentation must never cost the call it observes
# ---------------------------------------------------------------------------


class _ExplodingTracer:
    def start_span(self, *a, **k):
        raise RuntimeError("span processor exploded")


def test_span_open_failure_never_breaks_the_broker_call(otel_broker, otel_exporter, monkeypatch):
    monkeypatch.setattr(otel, "tracer", lambda: _ExplodingTracer())
    _FakeUpstream.body = (
        b'{"model":"m","stop_reason":"end_turn","content":[],"usage":{"input_tokens":1,"output_tokens":1}}'
    )
    tok = ticket_repo().mint("chat_otel_boom", "main", ttl_seconds=60)

    r = _post(otel_broker, tok, "/api/broker/anthropic/v1/messages", {"model": "m", "messages": []})
    assert r.status_code == 200, r.text
    assert otel_exporter.get_finished_spans() == ()


def test_span_open_failure_never_breaks_trace_generation(otel_exporter, monkeypatch):
    monkeypatch.setattr(otel, "tracer", lambda: _ExplodingTracer())
    with trace_generation(provider="anthropic", model="m") as cap:
        cap.set_tokens(1, 1)
    assert otel_exporter.get_finished_spans() == ()


@pytest.mark.parametrize(
    "raw",
    [
        "Authorization=%20Bearer%20secret",
        "Authorization=Bearer%20secret%20",
        "Authorization=Bearer%C2%A0secret",
        "Authorization=%C2%A0Bearer",
    ],
)
def test_a_header_value_an_http_client_would_quote_is_never_used(runtime_otel, raw):
    """``requests`` refuses a value with leading whitespace and quotes it in
    its error, which the OTLP SDK logs; such a value must never reach it."""
    settings, _ = runtime_otel
    settings["endpoint"] = "https://collector.example"
    settings["headers"] = raw
    assert otel.collector() is None


def test_the_sampler_keeps_the_deployments_own_sampling(monkeypatch):
    from opentelemetry.sdk.trace.sampling import Decision

    from src.observability.otel_export import ConfiguredEndpointSampler

    monkeypatch.setenv("OTEL_TRACES_SAMPLER", "always_off")
    sampler = ConfiguredEndpointSampler(lambda: True)
    assert sampler.should_sample(None, 1, "agnes.test").decision == Decision.DROP

    monkeypatch.delenv("OTEL_TRACES_SAMPLER")
    sampler = ConfiguredEndpointSampler(lambda: True)
    assert sampler.should_sample(None, 1, "agnes.test").decision == Decision.RECORD_AND_SAMPLE


def test_nothing_is_exported_or_rebuilt_after_shutdown():
    from opentelemetry.sdk.trace.export import SpanExportResult

    from src.observability.otel_export import ConfiguredSpanExporter

    factory = _RecordingExporterFactory()
    exporter = ConfiguredSpanExporter(lambda: otel.ExportTarget("https://c.example"), factory)
    assert exporter.export([]) == SpanExportResult.SUCCESS
    exporter.shutdown()
    assert exporter.export([]) == SpanExportResult.FAILURE
    assert len(factory.built) == 1


def test_a_batch_goes_to_the_target_resolved_for_it():
    """A second export cannot resolve, rebuild or send while the first is
    between resolving its target and sending, so a slow first batch can never
    reinstall a target the second one already replaced."""
    import threading

    from src.observability.otel_export import ConfiguredSpanExporter

    first_resolving = threading.Event()
    release_first = threading.Event()
    targets = iter([otel.ExportTarget("https://old.example"), otel.ExportTarget("https://new.example")])

    def resolve():
        target = next(targets)
        if target.endpoint == "https://old.example":
            first_resolving.set()
            assert release_first.wait(5)
        return target

    factory = _RecordingExporterFactory()
    exporter = ConfiguredSpanExporter(resolve, factory)
    first = threading.Thread(target=exporter.export, args=([],))
    first.start()
    assert first_resolving.wait(5)
    second = threading.Thread(target=exporter.export, args=([],))
    second.start()
    second.join(0.2)
    assert second.is_alive()
    release_first.set()
    first.join(5)
    second.join(5)
    assert [endpoint for endpoint, _ in factory.built] == ["https://old.example", "https://new.example"]
    assert exporter._target.endpoint == "https://new.example"


@pytest.fixture
def fast_backoff(monkeypatch):
    from src.observability import otel_export

    monkeypatch.setattr(otel_export.random, "uniform", lambda a, b: 0.001)


def _guarded_exporter_answering(monkeypatch, answers):
    import httpx

    calls = []

    def handler(request):
        calls.append(request)
        answer = answers[min(len(calls), len(answers)) - 1]
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer)

    _mock_guarded_client(monkeypatch, handler)
    exporter = otel._otlp_trace_exporter(otel.ExportTarget("https://collector.example"))
    return exporter, calls


def test_a_transient_collector_failure_is_retried(monkeypatch, fast_backoff):
    import httpx
    from opentelemetry.sdk.trace.export import SpanExportResult

    exporter, calls = _guarded_exporter_answering(monkeypatch, [503, 429, httpx.ConnectError("refused"), 408, 200])
    try:
        assert exporter.export(_one_span()) == SpanExportResult.SUCCESS
    finally:
        exporter.shutdown()
    assert len(calls) == 5


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_a_permanent_collector_refusal_is_not_retried(monkeypatch, fast_backoff, status):
    from opentelemetry.sdk.trace.export import SpanExportResult

    exporter, calls = _guarded_exporter_answering(monkeypatch, [status, 200])
    try:
        assert exporter.export(_one_span()) == SpanExportResult.FAILURE
    finally:
        exporter.shutdown()
    assert len(calls) == 1


def test_retries_stop_at_the_attempt_cap(monkeypatch, fast_backoff):
    from opentelemetry.sdk.trace.export import SpanExportResult

    from src.observability import otel_export

    exporter, calls = _guarded_exporter_answering(monkeypatch, [503])
    try:
        assert exporter.export(_one_span()) == SpanExportResult.FAILURE
    finally:
        exporter.shutdown()
    assert len(calls) == otel_export._MAX_ATTEMPTS


def test_retries_stop_when_the_export_timeout_runs_out(monkeypatch):
    from opentelemetry.sdk.trace.export import SpanExportResult

    exporter, calls = _guarded_exporter_answering(monkeypatch, [503])
    exporter._timeout_seconds = 0.5
    try:
        assert exporter.export(_one_span()) == SpanExportResult.FAILURE
    finally:
        exporter.shutdown()
    assert len(calls) == 1


def test_a_blank_vault_row_pauses_export(runtime_otel):
    runtime_otel[0]["endpoint"] = "https://collector.example"
    runtime_otel[0]["headers"] = "   "
    assert otel.collector() is None


class _RowsEngine:
    def __init__(self, rows):
        self.rows = rows
        self.connects = 0

    def run_span_rows(self, _ids):
        self.connects += 1
        return self.rows

    def step_span_rows(self, _ids):
        self.connects += 1
        return self.rows


def _workflow_run_row(**over):
    from datetime import UTC, datetime

    row = {
        "id": "wfr_1",
        "root_run_id": "wfr_1",
        "parent_run_id": None,
        "depth": 0,
        "artifact_id": "art_1",
        "version_number": 3,
        "trigger_kind": "manual",
        "mode": "live",
        "state": "failed",
        "started_at": datetime(2026, 10, 1, 8, 0, 0, 123456, tzinfo=UTC),
        "finished_at": datetime(2026, 10, 1, 8, 30, 5, 654321, tzinfo=UTC),
        "goal": "secret goal",
        "error": "secret error",
        "output": {"x": "secret output"},
    }
    row.update(over)
    return row


@pytest.fixture
def workflows_on(monkeypatch):
    monkeypatch.setattr("app.instance_config.get_agent_workflows_works", lambda: True)


def test_workflow_run_span_carries_only_allowlisted_attributes(otel_exporter, workflows_on):
    from src.workflows.engine import telemetry

    telemetry.runs_finished(_RowsEngine([_workflow_run_row()]), ["wfr_1"])
    (span,) = otel_exporter.get_finished_spans()
    assert span.name == "workflow.run"
    assert set(span.attributes) == {
        "agnes.kind",
        "agnes.workflow.run_id",
        "agnes.workflow.artifact_id",
        "agnes.workflow.version",
        "agnes.workflow.root_run_id",
        "agnes.workflow.depth",
        "agnes.workflow.trigger_kind",
        "agnes.workflow.mode",
        "agnes.workflow.state",
        "agnes.workflow.duration_ms",
    }
    assert span.status.status_code.name == "ERROR"
    assert span.status.description is None
    assert not any("secret" in str(v) for v in span.attributes.values())


def test_workflow_span_is_backdated_to_the_database_times(otel_exporter, workflows_on):
    from src.workflows.engine import telemetry

    row = _workflow_run_row()
    telemetry.runs_finished(_RowsEngine([row]), ["wfr_1"])
    (span,) = otel_exporter.get_finished_spans()
    assert span.start_time == 1_790_841_600_123_456_000
    assert span.end_time == 1_790_843_405_654_321_000
    assert span.attributes["agnes.workflow.duration_ms"] == 1805530


def test_a_run_cancelled_before_it_started_is_a_zero_length_span(otel_exporter, workflows_on):
    from src.workflows.engine import telemetry

    row = _workflow_run_row(state="cancelled", started_at=None)
    telemetry.runs_finished(_RowsEngine([row]), ["wfr_1"])
    (span,) = otel_exporter.get_finished_spans()
    assert span.start_time == span.end_time
    assert span.attributes["agnes.workflow.state"] == "cancelled"
    assert span.attributes["agnes.workflow.duration_ms"] == 0
    assert span.status.status_code.name == "OK"


def test_internal_marker_steps_emit_no_span(otel_exporter, workflows_on):
    from src.workflows.engine import telemetry

    base = {**_workflow_run_row(), "run_id": "wfr_1", "attempts": 1, "agent_run_id": None}
    rows = [
        {**base, "id": "wfs_1", "step_path": "__input"},
        {**base, "id": "wfs_2", "step_path": "round:iter"},
        {**base, "id": "wfs_3", "step_path": "draft"},
    ]
    telemetry.steps_finished(_RowsEngine(rows), ["wfs_1", "wfs_2", "wfs_3"])
    (span,) = otel_exporter.get_finished_spans()
    assert span.name == "workflow.step"
    assert span.attributes["agnes.workflow.step_path"] == "draft"


def test_a_failing_exporter_never_breaks_the_workflow(otel_exporter, monkeypatch, workflows_on):
    from src.workflows.engine import telemetry

    def boom(*_a, **_k):
        raise RuntimeError("collector down")

    monkeypatch.setattr(otel, "tracer", boom)
    telemetry.runs_finished(_RowsEngine([_workflow_run_row()]), ["wfr_1"])
    telemetry.steps_finished(_RowsEngine([]), ["wfs_1"])
    assert otel_exporter.get_finished_spans() == ()


def test_nothing_is_emitted_or_queried_while_otlp_is_not_configured():
    from src.workflows.engine import telemetry

    otel.shutdown_otel()
    engine = _RowsEngine([_workflow_run_row()])
    telemetry.runs_finished(engine, ["wfr_1"])
    telemetry.steps_finished(engine, ["wfs_1"])
    assert engine.connects == 0


def test_nothing_is_emitted_while_the_workflows_switch_is_off(otel_exporter, monkeypatch):
    from src.workflows.engine import telemetry

    monkeypatch.setattr("app.instance_config.get_agent_workflows_works", lambda: False)
    engine = _RowsEngine([_workflow_run_row(state="cancelled")])
    telemetry.runs_finished(engine, ["wfr_1"])
    assert engine.connects == 0
    assert otel_exporter.get_finished_spans() == ()


def test_an_action_step_finished_through_the_receipt_emits_one_step_span(monkeypatch):
    from types import SimpleNamespace

    from src.workflows.engine.executors import SendResult
    from src.workflows.engine.walk import Walk

    emitted = []
    repo = SimpleNamespace(step_spans=emitted.append)

    def record_result(*_a, in_txn, **_k):
        in_txn(object(), {"id": "rcpt_1"})
        return {"id": "rcpt_1"}

    walk = object.__new__(Walk)
    walk.info = SimpleNamespace(run={"mode": "test", "root_run_id": "wfr_1"})
    walk.co = SimpleNamespace(
        engine=repo, dispatcher=SimpleNamespace(record_result=record_result), fence=None, last_output={}
    )
    monkeypatch.setattr(Walk, "repo_finish_in", lambda *_a, **_k: True)
    contract = SimpleNamespace(effect="write", name="x.y")
    result = walk.record(
        {},
        {"id": "wfs_1"},
        contract,
        None,
        {"id": "att_1", "invocation_id": "inv_1"},
        SendResult(outcome="accepted"),
        1,
    )
    assert result is None
    assert emitted == [["wfs_1"]]


def test_a_brain_step_span_records_its_decision_and_parents_the_model_calls_inside_it(otel_exporter):
    from src.brain_testing.context import bind_test_run
    from src.corporate_memory.autopilot import Settled, _judge_step
    from src.observability.brain_step import brain_step

    @brain_step("judge", _judge_step)
    def settle(proposal_id: str) -> Settled:
        with trace_generation(provider="anthropic", model="claude-x", purpose="judge"):
            pass
        return Settled(proposal_id=proposal_id, outcome="held", reason="conflict", item_id="mem_1")

    @brain_step("judge", _judge_step)
    def broken(proposal_id: str) -> Settled:
        raise RuntimeError("boom")

    @brain_step("judge", _judge_step)
    def approve(proposal_id: str) -> Settled:
        return Settled(proposal_id=proposal_id, outcome="approved", reason="Jana said the warranty is 24 months")

    with bind_test_run("bsr_00000000000000aa"):
        settle("prop_1")
    with pytest.raises(RuntimeError):
        broken("prop_2")
    approve("prop_3")

    model, step, failed, approved = otel_exporter.get_finished_spans()
    attrs = dict(step.attributes)
    assert step.name == "agnes.brain.step judge"
    assert model.parent.span_id == step.context.span_id
    assert attrs["agnes.brain.decision"] == "held"
    assert attrs["agnes.brain.reason"] == "conflict"
    assert list(attrs["agnes.brain.subject_ids"]) == ["prop_1", "mem_1"]
    assert attrs["agnes.test_run_id"] == "bsr_00000000000000aa"
    assert failed.status.status_code.name == "ERROR"
    assert "agnes.brain.decision" not in dict(failed.attributes)
    assert dict(approved.attributes)["agnes.brain.decision"] == "approved"
    assert "agnes.brain.reason" not in dict(approved.attributes)
