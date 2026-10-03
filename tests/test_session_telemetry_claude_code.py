import json

from src.session_telemetry.claude_code import events_from_logs, events_from_spans
from src.session_telemetry.otlp import decode_logs, decode_traces
from tests.session_telemetry_fixtures import batches, fixture_dir


def _events(name):
    logs = [r for s, b in batches(name) if s == "logs" for r in decode_logs(b)]
    spans = [x for s, b in batches(name) if s == "traces" for x in decode_traces(b)]
    return events_from_logs(logs) + events_from_spans(spans)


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
