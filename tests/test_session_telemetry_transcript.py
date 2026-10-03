from src.session_telemetry.transcript import events_from_transcript
from tests.session_telemetry_fixtures import transcript_lines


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
    for prefix in ("p:", "u:", "t:", "r:"):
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
