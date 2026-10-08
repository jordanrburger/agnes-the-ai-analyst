import json

from src.session_telemetry.claude_code import events_from_logs, events_from_spans
from src.session_telemetry.otlp import decode_logs, decode_traces
from tests.session_telemetry_fixtures import batches, fixture_dir


def _events(name):
    logs = [r for s, b in batches(name) if s == "logs" for r in decode_logs(b)]
    spans = [x for s, b in batches(name) if s == "traces" for x in decode_traces(b)]
    return events_from_logs(logs) + events_from_spans(spans)


def _decoded(name):
    logs = [r for s, b in batches(name) if s == "logs" for r in decode_logs(b)]
    spans = [x for s, b in batches(name) if s == "traces" for x in decode_traces(b)]
    return logs, spans


def _client(name):
    text = (fixture_dir(name) / "client.json").read_text()
    return json.loads(text[text.index("{") :])


def test_tokens_equal_the_clients_own_report():
    usage = {e.event_key: e for e in _events("claude_rich") if e.kind == "usage"}
    (reported,) = _client("claude_rich")["modelUsage"].values()
    assert sum(e.input_tokens for e in usage.values()) == reported["inputTokens"]
    assert sum(e.output_tokens for e in usage.values()) == reported["outputTokens"]
    assert sum(e.cache_read_tokens for e in usage.values()) == reported["cacheReadInputTokens"]
    assert sum(e.cache_write_tokens for e in usage.values()) == reported["cacheCreationInputTokens"]


def test_subagent_calls_are_marked():
    agents = {e.agent for e in _events("claude_rich") if e.kind == "usage"}
    assert "general-purpose" in agents


def test_rejected_call_is_a_call_and_an_error_result():
    events = _events("claude_rich")
    results = {e.ref: e for e in events if e.kind == "tool_result"}
    calls = {e.ref: e for e in events if e.kind == "tool_call"}
    assert len({k for k in calls}) == 5
    assert sum(1 for r in results.values() if r.is_error) == 1
    assert set(results) == set(calls)


def test_tool_output_is_stored():
    outputs = [e.content or "" for e in _events("claude_rich") if e.kind == "tool_result"]
    assert any("KIWI" in o for o in outputs)
    assert any("PINEAPPLE-42" in o for o in outputs)


def test_slash_command_prompt_keeps_the_command_name():
    prompts = [e for e in _events("claude_slash") if e.kind == "prompt"]
    assert len(prompts) == 1
    assert prompts[0].attrs.get("command_name") == "hello"
    assert prompts[0].event_key.startswith("p:")


def test_proxy_session_without_request_ids_keeps_every_call():
    logs = [r for s, b in batches("claude_rich") if s == "logs" for r in decode_logs(b)]
    stripped = []
    for r in logs:
        attrs = {k: v for k, v in r.attrs.items() if k not in ("request_id", "client_request_id")}
        stripped.append(type(r)(service=r.service, resource=r.resource, attrs=attrs, time_ns=r.time_ns))
    with_ids = [e for e in events_from_logs(logs) if e.kind == "usage"]
    without = [e for e in events_from_logs(stripped) if e.kind == "usage"]
    assert len({e.event_key for e in without}) == len({e.event_key for e in with_ids})


def test_every_event_belongs_to_the_session():
    sids = {e.client_session_id for e in _events("claude_rich")}
    assert len(sids) == 1 and sids == {_client("claude_rich")["session_id"]}


def _decoded(name):
    logs = [r for s, b in batches(name) if s == "logs" for r in decode_logs(b)]
    spans = [x for s, b in batches(name) if s == "traces" for x in decode_traces(b)]
    return logs, spans


def test_only_the_denied_call_is_an_error_result():
    events = _events("claude_rich")
    verdicts = {}
    for e in events:
        if e.kind == "tool_result" and e.is_error is not None:
            verdicts.setdefault(e.ref, set()).add(e.is_error)
    assert len(verdicts) == 5
    assert sum(1 for v in verdicts.values() if v == {True}) == 1
    assert sum(1 for v in verdicts.values() if v == {False}) == 4


def test_span_without_its_execution_span_has_no_verdict():
    _, spans = _decoded("claude_rich")
    tools = [s for s in spans if s.name == "claude_code.tool"]
    kept = [s for s in spans if s.name == "claude_code.tool"]
    results = [e for e in events_from_spans(kept) if e.kind == "tool_result"]
    assert len(tools) == 5
    assert results and all(e.is_error is None for e in results)


def test_call_content_comes_from_the_log_only():
    events = _events("claude_rich")
    calls = [e for e in events if e.kind == "tool_call"]
    from_span = [e for e in calls if e.content is None]
    assert from_span
    assert any(e.attrs.get("command") for e in from_span)
    assert any(e.content for e in calls)


def test_prompt_without_an_id_gets_a_hash_key():
    logs, _ = _decoded("claude_slash")
    stripped = []
    for r in logs:
        attrs = {k: v for k, v in r.attrs.items() if k != "prompt.id"}
        stripped.append(type(r)(service=r.service, resource=r.resource, attrs=attrs, time_ns=r.time_ns))
    prompts = [e for e in events_from_logs(stripped) if e.kind == "prompt"]
    assert len(prompts) == 1
    assert prompts[0].event_key.startswith("p:h:")


def _log(**attrs):
    from src.session_telemetry.otlp import LogRecord

    base = {"session.id": "s1", "event.timestamp": "2026-10-03T08:00:00Z"}
    return LogRecord(service="claude-code", resource={}, attrs={**base, **attrs}, time_ns=0)


def test_odd_attribute_values_never_sink_the_batch():
    records = [
        _log(**{"event.name": "api_request", "duration_ms": 10**30, "request_id": "huge", "input_tokens": -5}),
        _log(**{"event.name": "api_request", "event.timestamp": "0001-01-01T00:00:00Z", "duration_ms": 5}),
        _log(**{"event.name": "user_prompt", "session.id": 42, "prompt": {"text": "hi"}, "prompt.id": 7}),
        _log(**{"event.name": "user_prompt", "session.id": {"x": 1}, "prompt": "lost"}),
        _log(**{"event.name": "assistant_response", "request_id": ["a", "b"], "response": ["x"]}),
        _log(**{"event.name": "tool_result", "tool_use_id": {"bad": 1}, "tool_name": "Bash"}),
        _log(**{"event.name": "api_error", "error": {"code": 500}, "event.sequence": 2**70}),
        _log(**{"event.name": "user_prompt", "prompt.id": "ok", "prompt": "valid"}),
    ]
    events = events_from_logs(records)
    by_key = {e.event_key: e for e in events}
    assert by_key["p:ok"].content == "valid" and by_key["p:ok"].client_session_id == "s1"
    assert by_key["u:huge"].input_tokens == 0
    assert by_key["p:7"].client_session_id == "42" and by_key["p:7"].content == '{"text": "hi"}'
    assert all(e.client_session_id for e in events)
    assert all(e.content is None or isinstance(e.content, str) for e in events)
    assert all(e.ref is None or isinstance(e.ref, str) for e in events)
    assert not any(e.content == "lost" for e in events)
    assert not any(e.kind == "tool_call" for e in events)


def test_odd_span_values_never_sink_the_batch():
    from src.session_telemetry.otlp import Span

    def span(tool_id, start, end, **attrs):
        return Span(
            service="claude-code",
            resource={},
            name="claude_code.tool",
            attrs={"session.id": "s1", "tool_use_id": tool_id, **attrs},
            start_ns=start,
            end_ns=end,
            events=(),
        )

    events = events_from_spans(
        [
            span("far", 10**30, 10**30),
            span(["list"], 1, 2),
            span(9, 1_000_000_000, 2_000_000_000, full_command={"argv": ["ls"]}, tool_name=3),
            span("ok", 1_000_000_000, 2_000_000_000, full_command="ls"),
        ]
    )
    assert {e.event_key for e in events} == {"t:9", "r:9", "t:ok", "r:ok"}
    by_key = {e.event_key: e for e in events}
    assert by_key["t:9"].attrs == {"command": '{"argv": ["ls"]}'} and by_key["t:9"].tool_name == "3"


def _tool_ids(path):
    lines = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return {
        block["id"]
        for line in lines
        if line.get("type") == "assistant"
        for block in line["message"]["content"]
        if isinstance(block, dict) and block.get("type") == "tool_use"
    }


def test_a_subagents_tool_calls_carry_the_agent():
    from src.session_telemetry.legacy_turns import rows_from_events

    rows = rows_from_events(_events("claude_subagent_tool"), source="telemetry")
    tools = [r for r in rows if r["kind"] in ("tool_call", "tool_result")]
    main = _tool_ids(fixture_dir("claude_subagent_tool") / "transcript.jsonl")
    sub = _tool_ids(fixture_dir("claude_subagent_tool") / "subagent-1.jsonl")
    assert main and sub and {r["ref"] for r in tools} == main | sub
    assert {r["ref"] for r in tools if r["agent"]} == sub
    assert len([r for r in tools if r["agent"]]) == 2 * len(sub)


def test_a_subagent_has_one_agent_value_on_every_row():
    events = _events("claude_subagent_tool")
    assert {e.agent for e in events if e.agent} == {"general-purpose"}
    tools = [e for e in events if e.kind in ("tool_call", "tool_result") and e.agent]
    assert tools and all(e.attrs.get("agent_id") for e in tools)


def test_without_the_model_call_span_the_dispatching_agent_names_the_subagent():
    _, spans = _decoded("claude_subagent_tool")
    kept = [s for s in spans if s.name != "claude_code.llm_request"]
    assert {e.agent for e in events_from_spans(kept) if e.agent} == {"general-purpose"}


def test_with_neither_span_the_id_stands_in():
    _, spans = _decoded("claude_subagent_tool")
    kept = [s for s in spans if s.name == "claude_code.tool"]
    names = {e.agent for e in events_from_spans(kept) if e.agent}
    assert names and "general-purpose" not in names


def test_desktop_code_tab_service_name_is_claude_code():
    from src.session_telemetry.otlp import LogRecord, Span

    def log(service):
        return LogRecord(
            service=service,
            resource={},
            attrs={
                "session.id": "s1",
                "event.timestamp": "2026-10-08T10:00:00Z",
                "event.name": "user_prompt",
                "prompt.id": "p1",
                "prompt": "hi",
            },
            time_ns=0,
        )

    def span(service):
        return Span(
            service=service,
            resource={},
            name="claude_code.tool",
            attrs={"session.id": "s1", "tool_use_id": "t1", "full_command": "ls"},
            start_ns=1_000_000_000,
            end_ns=2_000_000_000,
            events=(),
        )

    assert [e.event_key for e in events_from_logs([log("claude-code-desktop")])] == ["p:p1"]
    assert {e.event_key for e in events_from_spans([span("claude-code-desktop")])} == {"t:t1", "r:t1"}
    assert events_from_logs([log("claude-code-unknown")]) == []
