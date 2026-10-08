import json
import pathlib

from services.session_pipeline import codex_rollout as C
from services.session_pipeline.lib import conversation_turns, parse_jsonl, parse_jsonl_text
from services.session_processors.usage_lib import iter_turn_usage

FIX = pathlib.Path(__file__).parent / "fixtures" / "codex" / "rollout-turns.jsonl"


def _records():
    return [json.loads(line) for line in FIX.read_text().splitlines()]


def test_detect_and_convert_shapes():
    records = _records()
    assert C.is_codex_rollout(records[0])
    out = C.convert(records)
    assert out[0]["type"] == "user" and out[0]["client"] == "codex" and out[0]["sessionId"]
    assistants = [r for r in out if r["type"] == "assistant"]
    assert assistants and all(r["message"]["role"] == "assistant" for r in assistants)
    assert all(r["codex_cli_version"] == "0.159.2" for r in out)
    tool_use = [b for r in assistants for b in r["message"]["content"] if b["type"] == "tool_use"]
    assert tool_use[0]["name"] == "shell" and tool_use[0]["input"] == {"cmd": "ls"}
    results = [b for r in out if r["type"] == "user" for b in r["message"]["content"] if b["type"] == "tool_result"]
    assert results[0]["tool_use_id"] == tool_use[0]["id"]
    assert len({r["uuid"] for r in out}) == len(out)
    assert out[1]["parentUuid"] == out[0]["uuid"]


def test_usage_is_a_delta_of_cumulative_totals_not_a_sum_of_snapshots():
    records = _records()
    totals = [
        r["payload"]["info"]["total_token_usage"]
        for r in records
        if r["type"] == "event_msg" and r["payload"].get("type") == "token_count"
    ]
    turns = list(iter_turn_usage(C.convert(records)))
    assert len(turns) == 2
    assert sum(t["output_tokens"] for t in turns) == totals[-1]["output_tokens"]
    assert sum(t["input_tokens"] + t["cache_read_tokens"] for t in turns) == totals[-1]["input_tokens"]
    assert all(t["model"] == "gpt-5.5" for t in turns)
    assert turns[1]["cache_read_tokens"] == 4700 - 1100


def test_conversation_turns_sees_only_the_talk():
    talk = conversation_turns(C.convert(_records()))
    assert [t["role"] for t in talk] == ["user", "assistant", "user", "assistant"]
    assert talk[0]["text"] == "List the files in the workspace"


def test_shared_reader_converts_transparently(tmp_path):
    p = tmp_path / "codex-x.jsonl"
    p.write_text(FIX.read_text())
    turns = parse_jsonl(p)
    assert turns[0]["type"] in ("user", "assistant") and turns[0].get("client") == "codex"
    assert parse_jsonl_text(FIX.read_text())[0].get("client") == "codex"


def test_claude_transcripts_pass_through_untouched(tmp_path):
    p = tmp_path / "c.jsonl"
    p.write_text('{"type": "user", "message": {"role": "user", "content": "hi"}}\n')
    assert parse_jsonl(p) == [{"type": "user", "message": {"role": "user", "content": "hi"}}]


def test_unknown_records_are_ignored():
    records = _records() + [{"type": "brand_new", "payload": {"x": 1}}, "junk"]
    assert C.convert(records) == C.convert(_records())


def test_session_search_finds_text_in_a_rollout(tmp_path):
    from src.session_search import scan

    p = tmp_path / "codex-x.jsonl"
    p.write_text(FIX.read_text())
    needle = json.loads(FIX.read_text().splitlines()[2])["payload"]["content"][0]["text"][:12]
    report = scan([("k", p)], needle)
    assert report.hits["k"].role == "user"


def _rollout(turn_totals):
    recs = [
        {
            "ordinal": 0,
            "timestamp": "t",
            "type": "session_meta",
            "payload": {"id": "s", "cwd": "/WS", "cli_version": "0.159.2"},
        }
    ]
    for totals in turn_totals:
        recs.append(
            {"ordinal": len(recs), "timestamp": "t", "type": "turn_context", "payload": {"cwd": "/WS", "model": "m"}}
        )
        recs.append(
            {
                "ordinal": len(recs),
                "timestamp": "t",
                "type": "response_item",
                "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "hi"}]},
            }
        )
        info = {"total_token_usage": totals, "last_token_usage": totals, "model_context_window": 1}
        recs.append(
            {
                "ordinal": len(recs),
                "timestamp": "t",
                "type": "event_msg",
                "payload": {"type": "token_count", "info": info},
            }
        )
    recs.append({"ordinal": len(recs), "timestamp": "t", "type": "event_msg", "payload": {"type": "task_complete"}})
    return recs


def _tot(i, c, o):
    return {
        "input_tokens": i,
        "cached_input_tokens": c,
        "cache_write_input_tokens": 0,
        "output_tokens": o,
        "reasoning_output_tokens": 0,
        "total_tokens": i + o,
    }


def test_a_counter_reset_counts_the_new_total_instead_of_zero():
    turns = list(iter_turn_usage(C.convert(_rollout([_tot(100, 0, 10), _tot(150, 20, 15), _tot(40, 0, 5)]))))
    assert [t["output_tokens"] for t in turns] == [10, 5, 5]
    assert [t["input_tokens"] + t["cache_read_tokens"] for t in turns] == [100, 50, 40]


def test_wrongly_typed_fields_do_not_reach_the_converted_records():
    from services.session_pipeline.codex_rollout import convert

    records = [
        {"type": "session_meta", "payload": {"id": "s1", "cwd": ["not", "a", "string"]}},
        {"type": "turn_context", "payload": {"model": {"nested": 1}, "cwd": 7}},
        {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": "hi"}},
    ]
    out = convert(records)
    assert len(out) == 1
    assert out[0]["cwd"] is None and out[0]["message"]["model"] is None


def test_a_rollout_the_converter_cannot_handle_is_read_as_no_records(monkeypatch):
    from services.session_pipeline import codex_rollout
    from services.session_pipeline.lib import parse_jsonl_text

    def boom(records):
        raise RuntimeError("unexpected shape")

    monkeypatch.setattr(codex_rollout, "convert", boom)
    assert parse_jsonl_text('{"type": "session_meta", "payload": {"id": "s1"}}\n') == []


def _count(inp, out):
    info = {"total_token_usage": {"input_tokens": inp, "cached_input_tokens": 0, "output_tokens": out}}
    return {"type": "event_msg", "payload": {"type": "token_count", "info": info}}


def _turn(ordinal):
    return {"type": "turn_context", "ordinal": ordinal, "timestamp": "2026-10-02T10:00:00Z", "payload": {"model": "m"}}


def _done():
    return {"type": "event_msg", "payload": {"type": "task_complete"}}


def _say(role, text, ordinal):
    return {"type": "response_item", "ordinal": ordinal, "payload": {"type": "message", "role": role, "content": text}}


_GROWING = [
    {"type": "session_meta", "payload": {"id": "s1", "cwd": "/w"}},
    _turn(1),
    _say("user", "go", 2),
    _count(100, 10),
    {"type": "event_msg", "payload": {"type": "turn_aborted"}},
    _turn(5),
    _say("assistant", "thinking", 6),
    _count(120, 15),
    _say("assistant", "done", 8),
    _count(150, 30),
    _done(),
    _turn(11),
    _count(170, 31),
]


def test_a_finished_turn_without_a_reply_keeps_its_usage_and_an_unfinished_one_waits():
    out = C.convert(_GROWING)
    turns = list(iter_turn_usage(out))
    assert [(t["input_tokens"], t["output_tokens"]) for t in turns] == [(100, 10), (50, 20)]
    assert [t["turn_uuid"] for t in turns] == ["s1:1:usage", "s1:8"]
    assert len({r["uuid"] for r in out}) == len(out)


def test_usage_rows_keep_their_identity_and_value_as_the_rollout_grows():
    seen: dict[str, tuple[int, int]] = {}
    for end in range(1, len(_GROWING) + 1):
        for t in iter_turn_usage(C.convert(_GROWING[:end])):
            value = (t["input_tokens"], t["output_tokens"])
            assert seen.setdefault(t["turn_uuid"], value) == value, (end, t["turn_uuid"])
    finished = C.convert([*_GROWING, _say("assistant", "late reply", 13), _count(200, 40), _done()])
    final = {t["turn_uuid"]: (t["input_tokens"], t["output_tokens"]) for t in iter_turn_usage(finished)}
    assert {k: final[k] for k in seen} == seen
    assert sum(v[0] for v in final.values()) == 200 and sum(v[1] for v in final.values()) == 40


def test_custom_tool_calls_become_tool_use_and_tool_result():
    records = [
        {"type": "session_meta", "payload": {"id": "s1", "cwd": "/w"}},
        _turn(1),
        {
            "type": "response_item",
            "ordinal": 2,
            "payload": {"type": "custom_tool_call", "call_id": "call_0", "name": "exec", "input": "text(1)"},
        },
        {
            "type": "response_item",
            "ordinal": 3,
            "payload": {
                "type": "custom_tool_call_output",
                "call_id": "call_0",
                "output": [{"type": "input_text", "text": "Script completed"}, {"type": "input_text", "text": "1"}],
            },
        },
    ]
    out = C.convert(records)
    use = out[0]["message"]["content"][0]
    result = out[1]["message"]["content"][0]
    assert use == {"type": "tool_use", "id": "call_0", "name": "exec", "input": {"arguments": "text(1)"}}
    assert result == {"type": "tool_result", "tool_use_id": "call_0", "content": "Script completed\n1"}


def test_the_usage_surface_follows_the_client_of_the_converted_records():
    from services.session_processors.usage import turn_surface

    assert turn_surface(C.convert(_records())) == "codex"
    assert turn_surface([{"type": "assistant", "uuid": "a", "message": {"role": "assistant"}}]) == "claude_code"
    assert turn_surface([]) == "claude_code"


def test_a_tool_output_that_is_not_text_items_is_kept_as_json():
    def result_of(ptype, output):
        records = [
            {"type": "session_meta", "payload": {"id": "s1", "cwd": "/w"}},
            {"type": "response_item", "ordinal": 1, "payload": {"type": ptype, "call_id": "c", "output": output}},
        ]
        return C.convert(records)[0]["message"]["content"][0]["content"]

    for ptype in ("function_call_output", "custom_tool_call_output"):
        assert result_of(ptype, ["first", "second"]) == '["first", "second"]'
        assert result_of(ptype, [{"type": "input_text", "text": "a"}, {"rows": 3}]) == json.dumps(
            [{"type": "input_text", "text": "a"}, {"rows": 3}]
        )
        assert result_of(ptype, [{"type": "input_text", "text": "a"}, {"type": "input_text", "text": "b"}]) == "a\nb"
        assert result_of(ptype, {"exit_code": 0}) == '{"exit_code": 0}'
        assert result_of(ptype, "plain") == "plain"
        assert result_of(ptype, []) == "[]"
