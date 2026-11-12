import json
from datetime import UTC, datetime, timedelta

from services.session_pipeline.codex_rollout import convert
from services.session_processors.usage_lib import compute_summary, iter_events, iter_turn_usage
from src.session_telemetry import codex
from src.session_telemetry.claude_code import events_from_logs, events_from_spans
from src.session_telemetry.events import make_event
from src.session_telemetry.legacy_turns import legacy_turns, rows_from_events
from src.session_telemetry.otlp import decode_logs, decode_traces
from src.session_telemetry.transcript import events_from_transcript
from tests.session_telemetry_fixtures import batches, fixture_dir, transcript_lines

FIELDS = (
    "user_messages",
    "assistant_messages",
    "tool_calls",
    "tool_errors",
    "skill_invocations",
    "subagent_dispatches",
    "mcp_calls",
    "slash_commands",
    "distinct_tools",
    "distinct_skills",
    "primary_model",
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_creation_tokens",
)


def _summary(turns):
    events = [e.__dict__ for e in iter_events(turns)]
    return compute_summary(turns, events)


def _telemetry_events(name):
    logs = [r for s, b in batches(name) if s == "logs" for r in decode_logs(b)]
    spans = [x for s, b in batches(name) if s == "traces" for x in decode_traces(b)]
    return events_from_logs(logs) + events_from_spans(spans) + codex.events_from_logs(logs)


def _telemetry_turns(name, include_agents, events=None):
    events = events or _telemetry_events(name)
    sid = events[0].client_session_id
    rows = rows_from_events(events, source="telemetry")
    return legacy_turns(rows, client_session_id=sid, include_agents=include_agents)


def test_summary_from_telemetry_equals_summary_from_the_file():
    for name in ("claude_rich", "claude_slash", "claude_subagent_tool"):
        from_file = _summary(transcript_lines(name))
        from_telemetry = _summary(_telemetry_turns(name, include_agents=False))
        assert {k: from_telemetry[k] for k in FIELDS} == {k: from_file[k] for k in FIELDS}, name


def test_codex_summary_from_telemetry_equals_summary_from_the_file():
    fields = (
        "user_messages",
        "assistant_messages",
        "tool_calls",
        "tool_errors",
        "distinct_tools",
        "input_tokens",
        "output_tokens",
        "cache_read_tokens",
        "cache_creation_tokens",
    )
    for name in ("codex_basic", "codex_multi"):
        from_file = _summary(convert(transcript_lines(name)))
        from_telemetry = _summary(_telemetry_turns(name, include_agents=False))
        assert {k: from_telemetry[k] for k in fields} == {k: from_file[k] for k in fields}, name


def test_prompts_count_only_what_the_person_typed():
    for name in ("claude_rich", "claude_slash", "claude_subagent_tool"):
        assert _summary(transcript_lines(name))["user_messages"] == 1, name
    for name in ("codex_basic", "codex_multi"):
        assert _summary(convert(transcript_lines(name)))["user_messages"] == 1, name


def test_a_private_session_keeps_its_prompt_count():
    from src.repositories.client_sessions_pg import _private_event

    for name in ("claude_slash", "claude_subagent_tool"):
        scrubbed = [_private_event(e) for e in _telemetry_events(name)]
        assert not any(e.content for e in scrubbed if e.kind == "prompt")
        turns = _telemetry_turns(name, include_agents=False, events=scrubbed)
        assert _summary(turns)["user_messages"] == 1, name


def test_with_agents_the_tool_calls_are_the_main_and_the_subagent_files():
    directory = fixture_dir("claude_subagent_tool")
    files = [transcript_lines("claude_subagent_tool")]
    for path in sorted(directory.glob("subagent-*.jsonl")):
        files.append([json.loads(line) for line in path.read_text().splitlines() if line.strip()])
    expected = sum(_summary(lines)["tool_calls"] for lines in files)
    assert len(files) == 2
    assert _summary(_telemetry_turns("claude_subagent_tool", include_agents=True))["tool_calls"] == expected


def test_subagent_calls_add_tokens_and_turns():
    without = _telemetry_turns("claude_rich", include_agents=False)
    with_agents = _telemetry_turns("claude_rich", include_agents=True)
    assert _summary(with_agents)["input_tokens"] > _summary(without)["input_tokens"]
    assert len(list(iter_turn_usage(with_agents))) > len(list(iter_turn_usage(without)))


def test_file_round_trip_keeps_the_summary():
    for name in ("claude_rich", "claude_slash", "codex_basic"):
        lines = transcript_lines(name)
        client, sid, events = events_from_transcript(lines)
        if client == "codex":
            lines = convert(lines)
        original = _summary(lines)
        rebuilt = _summary(legacy_turns(rows_from_events(events, source="file"), client_session_id=sid))
        assert {k: rebuilt[k] for k in FIELDS} == {k: original[k] for k in FIELDS}, name


def test_every_usage_turn_has_a_stable_uuid():
    turns = _telemetry_turns("claude_rich", include_agents=True)
    uuids = [t["turn_uuid"] for t in iter_turn_usage(turns)]
    assert all(uuids) and len(uuids) == len(set(uuids))


def _at(second):
    return datetime(2026, 10, 3, 12, 0, second, tzinfo=UTC)


def test_rows_fill_like_the_repository():
    first = make_event("claude_code", "s", "t:1", "tool_call", _at(1), ref="1", attrs={"command": "ls", "a": 1})
    second = make_event(
        "claude_code",
        "s",
        "t:1",
        "tool_call",
        _at(5),
        ref="1",
        tool_name="Bash",
        content='{"x": 1}',
        attrs={"a": 2, "b": 3},
    )
    [row] = rows_from_events([first, second], source="telemetry")
    assert row["occurred_at"] == _at(1)
    assert row["tool_name"] == "Bash" and row["content"] == '{"x": 1}'
    assert row["attrs"] == {"command": "ls", "a": 1, "b": 3}
    assert row["source"] == "telemetry"


def test_anchoring_applies_to_telemetry_only():
    events = [
        make_event("claude_code", "s", "u:q", "usage", _at(1), ref="q"),
        make_event("claude_code", "s", "m:x", "response", _at(9), ref="q"),
        make_event("claude_code", "s", "t:1", "tool_call", _at(2), ref="1"),
        make_event("claude_code", "s", "r:1", "tool_result", _at(8), ref="1"),
    ]
    anchored = {r["event_key"]: r["occurred_at"] for r in rows_from_events(events, source="telemetry")}
    assert anchored["m:x"] == _at(1) and anchored["r:1"] == _at(2)
    kept = {r["event_key"]: r["occurred_at"] for r in rows_from_events(events, source="file")}
    assert kept["m:x"] == _at(9) and kept["r:1"] == _at(8)


def test_span_tool_call_takes_its_input_from_the_command():
    events = [
        make_event("claude_code", "s", "u:q", "usage", _at(1), ref="q", model="m", input_tokens=1),
        make_event("claude_code", "s", "t:1", "tool_call", _at(2), ref="1", tool_name="Bash", attrs={"command": "ls"}),
    ]
    turns = legacy_turns(rows_from_events(events, source="telemetry"), client_session_id="s")
    [block] = [b for t in turns if t["type"] == "assistant" for b in t["message"]["content"]]
    assert block["input"] == {"command": "ls"}


def _at(seconds):
    return datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=seconds)


def _tool_uses(lines):
    return [
        b for t in lines if t["type"] == "assistant" for b in t["message"]["content"] if b.get("type") == "tool_use"
    ]


def test_a_subagents_tool_calls_attach_to_its_own_model_call():
    turns = _telemetry_turns("claude_subagent_tool", include_agents=True)
    agent_lines = [t for t in turns if t.get("agent")]
    assert agent_lines and _tool_uses(agent_lines)
    assert {t.get("agent") for t in turns} == {None, "general-purpose"}
    agent_ids = {u["id"] for u in _tool_uses(agent_lines)}
    assert all(b["id"] not in agent_ids for b in _tool_uses([t for t in turns if not t.get("agent")]))


def test_every_line_names_its_client_and_codex_reads_as_codex():
    from services.session_processors.usage import turn_surface

    _, sid, events = events_from_transcript(transcript_lines("codex_multi"))
    turns = legacy_turns(rows_from_events(events, source="file"), client_session_id=sid, client="codex")
    assert turns and all(t["client"] == "codex" for t in turns)
    assert turn_surface(turns) == "codex"
    assert turn_surface(_telemetry_turns("claude_rich", include_agents=True)) == "claude_code"


def test_an_unresolved_agent_id_takes_the_name_another_row_carries():
    events = [
        make_event(
            "claude_code", "s", "u:q", "usage", _at(1), ref="q", model="m", input_tokens=1, agent="general-purpose"
        ),
        make_event(
            "claude_code",
            "s",
            "t:1",
            "tool_call",
            _at(2),
            ref="1",
            tool_name="Bash",
            agent="a1",
            attrs={"agent_id": "a1"},
        ),
        make_event(
            "claude_code",
            "s",
            "t:2",
            "tool_call",
            _at(3),
            ref="2",
            tool_name="Read",
            agent="general-purpose",
            attrs={"agent_id": "a1"},
        ),
    ]
    turns = legacy_turns(rows_from_events(events, source="telemetry"), client_session_id="s")
    assert {t.get("agent") for t in turns} == {"general-purpose"}
    assert len(_tool_uses(turns)) == 2 and len(turns) == 1


def test_a_codex_tool_call_with_plain_text_arguments_keeps_them():
    code = 'const r = await tools.exec_command({cmd:"cat door.txt"});\ntext(r.output);\n'
    events = [
        make_event("codex", "s", "u:q", "usage", _at(1), ref="q", model="m", input_tokens=1),
        make_event("codex", "s", "t:1", "tool_call", _at(2), ref="1", tool_name="exec", content=code),
    ]
    turns = legacy_turns(rows_from_events(events, source="telemetry"), client_session_id="s", client="codex")
    [block] = [b for t in turns if t["type"] == "assistant" for b in t["message"]["content"]]
    assert block["input"] == {"arguments": code}
