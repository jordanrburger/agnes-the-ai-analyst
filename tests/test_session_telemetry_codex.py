import re

from src.session_telemetry.codex import events_from_logs, is_codex
from src.session_telemetry.otlp import decode_logs
from tests.session_telemetry_fixtures import batches, fixture_dir


def _events():
    return events_from_logs([r for s, b in batches("codex_basic") if s == "logs" for r in decode_logs(b)])


def test_service_name_detection():
    assert is_codex("codex_exec") and is_codex("codex-cli") and not is_codex("claude-code")


def test_tokens_equal_the_total_the_client_printed():
    out = (fixture_dir("codex_basic") / "client.out").read_text()
    printed = int(re.sub(r"\D", "", re.search(r"tokens used\s*\n\s*([^\n]+)", out).group(1)))
    usage = [e for e in _events() if e.kind == "usage"]
    assert sum(e.input_tokens + e.output_tokens for e in usage) == printed


def test_transcript_has_prompt_tool_call_result_and_answer():
    kinds = {e.kind for e in _events()}
    assert {"prompt", "tool_call", "tool_result", "response"} <= kinds
    answers = [e.content for e in _events() if e.kind == "response"]
    assert answers[-1].strip() == "The colour of the door is teal."


def test_session_id_is_the_conversation_id():
    out = (fixture_dir("codex_basic") / "client.out").read_text()
    sid = re.search(r"session id: ([0-9a-f-]+)", out).group(1)
    assert {e.client_session_id for e in _events()} == {sid}


def test_odd_attribute_values_never_sink_the_batch():
    from src.session_telemetry.otlp import LogRecord

    def log(**attrs):
        base = {"conversation.id": "c1", "event.timestamp": "2026-10-03T08:00:00Z"}
        return LogRecord(service="codex_exec", resource={}, attrs={**base, **attrs}, time_ns=0)

    completed = {"event.name": "codex.sse_event", "event.kind": "response.completed", "ttft_ms": 1}
    events = events_from_logs(
        [
            log(**{"event.name": "codex.tool_result", "call_id": "big", "duration_ms": 10**30, "output": {"a": 1}}),
            log(**{"event.name": "codex.tool_result", "call_id": ["x"], "output": "lost"}),
            log(**completed, input_token_count=5, cached_token_count=9, output_token_count=-3),
            log(**{"event.name": "codex.agent_response", "conversation.id": 77, "item.id": 5, "response": [1]}),
            log(**{"event.name": "codex.user_prompt", "conversation.id": None, "prompt": "lost"}),
            log(**{"event.name": "codex.user_prompt", "prompt": "valid"}),
        ]
    )
    by_key = {e.event_key: e for e in events}
    assert by_key["r:big"].content == '{"a": 1}' and by_key["t:big"].occurred_at == by_key["r:big"].occurred_at
    [usage] = [e for e in events if e.kind == "usage"]
    assert (usage.input_tokens, usage.output_tokens, usage.cache_read_tokens) == (0, 0, 9)
    assert by_key["m:5"].client_session_id == "77" and by_key["m:5"].content == "[1]"
    assert [e.content for e in events if e.kind == "prompt"] == ["valid"]
    assert all(e.client_session_id for e in events)


def _set_events(name):
    return events_from_logs([r for s, b in batches(name) if s == "logs" for r in decode_logs(b)])


def _rollout_call_ids(name):
    from tests.session_telemetry_fixtures import transcript_lines

    return {
        line["payload"]["call_id"]
        for line in transcript_lines(name)
        if line.get("type") == "response_item" and str(line["payload"].get("type", "")).endswith("call")
    }


def test_only_the_model_level_call_of_a_script_is_kept():
    for name in ("codex_basic", "codex_multi"):
        tools = [e for e in _set_events(name) if e.kind in ("tool_call", "tool_result")]
        assert {e.ref for e in tools} == _rollout_call_ids(name), name
        assert not [e.event_key for e in tools if e.ref.startswith("exec-")], name


def test_the_model_level_result_holds_the_output():
    outputs = {e.ref: e.content or "" for e in _set_events("codex_multi") if e.kind == "tool_result"}
    assert len(outputs) == 3
    assert any("The colour of the door is teal." in o for o in outputs.values())
    assert any("PINEAPPLE-42" in o for o in outputs.values())


def test_a_model_call_is_placed_before_the_tool_calls_it_issued():
    events = sorted(_set_events("codex_multi"), key=lambda e: e.occurred_at)
    kinds = [e.kind for e in events if e.kind in ("usage", "tool_call")]
    assert kinds == ["usage", "tool_call", "usage", "tool_call", "usage", "tool_call", "usage"]
