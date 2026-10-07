import pytest

from src.session_telemetry.transcript import events_from_transcript
from tests.session_telemetry_fixtures import fixture_dir, transcript_lines


def test_claude_transcript_keys_meet_the_telemetry_keys():
    from src.session_telemetry.claude_code import events_from_logs, events_from_spans
    from src.session_telemetry.otlp import decode_logs, decode_traces
    from tests.session_telemetry_fixtures import batches

    logs = [r for s, b in batches("claude_rich") if s == "logs" for r in decode_logs(b)]
    spans = [x for s, b in batches("claude_rich") if s == "traces" for x in decode_traces(b)]
    telemetry = {e.event_key for e in events_from_logs(logs) + events_from_spans(spans) if e.agent is None}
    client, _, events = events_from_transcript(transcript_lines("claude_rich"))
    from_file = {e.event_key for e in events}
    assert client == "claude_code"
    for prefix in ("p:", "u:", "t:", "r:", "m:"):
        assert {k for k in telemetry if k.startswith(prefix)} <= {k for k in from_file if k.startswith(prefix)}, prefix


def test_one_usage_row_per_message():
    lines = transcript_lines("claude_rich")
    message_ids = {
        x["message"]["id"] for x in lines if x.get("type") == "assistant" and x.get("message", {}).get("usage")
    }
    _, _, events = events_from_transcript(lines)
    assert len([e for e in events if e.kind == "usage"]) == len(message_ids)


def test_slash_command_is_kept():
    _, _, events = events_from_transcript(transcript_lines("claude_slash"))
    prompts = [e for e in events if e.kind == "prompt"]
    assert [p.attrs.get("command_name") for p in prompts] == ["hello"]


def test_codex_rollout_is_converted():
    client, _, events = events_from_transcript(transcript_lines("codex_basic"))
    assert client == "codex"
    assert {"prompt", "tool_call", "tool_result", "response", "usage"} <= {e.kind for e in events}


def test_keys_are_unique():
    for name in ("claude_rich", "claude_slash", "codex_basic"):
        _, _, events = events_from_transcript(transcript_lines(name))
        keys = [e.event_key for e in events]
        assert len(keys) == len(set(keys)), name


def test_tool_result_error_is_taken_from_the_block():
    lines = [
        {
            "type": "user",
            "uuid": "a",
            "sessionId": "s",
            "timestamp": "2026-01-01T00:00:00Z",
            "message": {"content": [{"type": "tool_result", "tool_use_id": "x", "content": "boom", "is_error": True}]},
        },
    ]
    _, _, events = events_from_transcript(lines)
    assert [(e.event_key, e.is_error) for e in events] == [("r:x", True)]


def test_prompt_without_id_gets_a_stable_hash_key():
    line = {"type": "user", "sessionId": "s", "timestamp": "2026-01-01T00:00:00Z", "message": {"content": "hi"}}
    _, _, first = events_from_transcript([line])
    _, _, second = events_from_transcript([line])
    assert first[0].event_key.startswith("p:") and first[0].event_key == second[0].event_key


def test_one_response_row_per_message_keyed_by_its_last_line():
    def line(uuid, block):
        return {
            "type": "assistant",
            "uuid": uuid,
            "sessionId": "s",
            "requestId": "req",
            "timestamp": "2026-01-01T00:00:00Z",
            "message": {"id": "msg", "model": "m", "content": [block]},
        }

    lines = [
        line("a", {"type": "thinking", "thinking": "hm"}),
        line("b", {"type": "text", "text": "one"}),
        line("c", {"type": "text", "text": "two"}),
        line("d", {"type": "tool_use", "id": "x", "name": "Bash", "input": {}}),
    ]
    _, _, events = events_from_transcript(lines)
    keys = {e.event_key: e for e in events}
    assert set(keys) == {"m:d", "m:d:t0", "t:x"}
    assert keys["m:d"].content == "one\ntwo"
    assert keys["m:d"].ref == "req"


def test_tool_result_is_cut_to_a_megabyte_of_bytes():
    big = "\u00e9" * (1024 * 1024)
    lines = [
        {
            "type": "user",
            "uuid": "a",
            "sessionId": "s",
            "timestamp": "2026-01-01T00:00:00Z",
            "message": {"content": [{"type": "tool_result", "tool_use_id": "x", "content": big}]},
        }
    ]
    _, _, events = events_from_transcript(lines)
    assert len(events[0].content.encode()) <= 1024 * 1024
    assert len(events[0].content.encode()) > 1024 * 1024 - 4


def test_odd_lines_never_sink_the_file():
    lines = [
        "not a record",
        ["also", "not"],
        {
            "type": "user",
            "sessionId": "s1",
            "uuid": "u1",
            "timestamp": "2026-10-03T08:00:00Z",
            "message": {"content": "hi"},
        },
        {
            "type": "assistant",
            "sessionId": "s1",
            "uuid": 5,
            "requestId": ["r"],
            "timestamp": "0001-01-01T00:00:00Z",
            "message": {"id": ["m"], "model": {"m": 1}, "content": [{"type": "text", "text": "odd"}]},
        },
        {
            "type": "assistant",
            "sessionId": "s1",
            "uuid": "a1",
            "requestId": "req1",
            "message": {
                "id": "msg1",
                "model": "m",
                "usage": {"input_tokens": 3, "output_tokens": 4},
                "content": [
                    {"type": "text", "text": "fine"},
                    {"type": "tool_use", "id": 8, "name": "Bash", "input": {}},
                ],
            },
        },
        {"type": "user", "sessionId": "s1", "message": {"content": [{"type": "tool_result", "tool_use_id": {"x": 1}}]}},
    ]
    client, sid, events = events_from_transcript(lines)
    by_key = {e.event_key: e for e in events}
    assert (client, sid) == ("claude_code", "s1")
    assert by_key["p:u1"].content == "hi" and by_key["m:a1"].content == "fine" and by_key["u:req1"].input_tokens == 3
    assert by_key["m:5"].content == "odd" and by_key["m:5"].model is None and by_key["m:5"].ref is None
    assert "t:8" in by_key and not any(e.kind == "tool_result" for e in events)


def test_a_file_without_a_session_id_yields_no_events():
    lines = [{"type": "user", "uuid": "u1", "message": {"content": "hi"}}]
    assert events_from_transcript(lines) == ("claude_code", "", [])


def test_token_counts_are_clamped_like_telemetry_counts():
    from src.session_telemetry.events import as_count

    lines = [
        {
            "type": "assistant",
            "sessionId": "s1",
            "uuid": "a1",
            "requestId": "req1",
            "timestamp": "2026-10-03T08:00:00Z",
            "message": {
                "id": "msg1",
                "model": "m",
                "usage": {
                    "input_tokens": -5,
                    "output_tokens": 2**70,
                    "cache_read_input_tokens": True,
                    "cache_creation_input_tokens": 7,
                },
                "content": [{"type": "text", "text": "x"}],
            },
        }
    ]
    [usage] = [e for e in events_from_transcript(lines)[2] if e.kind == "usage"]
    assert usage.input_tokens == 0 and usage.cache_read_tokens == 0 and usage.cache_write_tokens == 7
    assert usage.output_tokens == as_count(2**70) < 2**63


@pytest.mark.parametrize("name", ["codex_basic", "codex_multi"])
def test_a_converted_codex_rollout_reads_like_the_raw_one(name):
    from services.session_pipeline.lib import parse_jsonl

    converted = parse_jsonl(fixture_dir(name) / "rollout.jsonl")
    assert events_from_transcript(converted, client="codex") == events_from_transcript(transcript_lines(name))


@pytest.mark.parametrize("name", ["claude_rich", "claude_subagent_tool"])
def test_naming_the_client_changes_nothing_for_claude(name):
    from services.session_pipeline.lib import parse_jsonl

    parsed = parse_jsonl(fixture_dir(name) / "transcript.jsonl")
    assert events_from_transcript(parsed, client="claude_code") == events_from_transcript(transcript_lines(name))
