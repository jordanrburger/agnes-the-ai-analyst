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


def test_a_turn_that_measured_tokens_but_produced_no_reply_keeps_its_usage():
    def count(inp, out):
        info = {"total_token_usage": {"input_tokens": inp, "cached_input_tokens": 0, "output_tokens": out}}
        return {"type": "event_msg", "payload": {"type": "token_count", "info": info}}

    records = [
        {"type": "session_meta", "payload": {"id": "s1", "cwd": "/w"}},
        {"type": "turn_context", "ordinal": 1, "timestamp": "2026-10-02T10:00:00Z", "payload": {"model": "m"}},
        {"type": "response_item", "payload": {"type": "message", "role": "user", "content": "go"}},
        count(100, 10),
        {"type": "turn_context", "ordinal": 4, "timestamp": "2026-10-02T10:01:00Z", "payload": {"model": "m"}},
        {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": "done"}},
        count(150, 30),
        {"type": "turn_context", "ordinal": 7, "timestamp": "2026-10-02T10:02:00Z", "payload": {"model": "m"}},
        count(170, 31),
    ]
    out = C.convert(records)
    turns = list(iter_turn_usage(out))
    assert [(t["input_tokens"], t["output_tokens"]) for t in turns] == [(100, 10), (50, 20), (20, 1)]
    assert len({t["turn_uuid"] for t in turns}) == 3
    assert len({r["uuid"] for r in out}) == len(out)
    assert out == C.convert(records)


def test_the_usage_surface_follows_the_client_of_the_converted_records():
    from services.session_processors.usage import turn_surface

    assert turn_surface(C.convert(_records())) == "codex"
    assert turn_surface([{"type": "assistant", "uuid": "a", "message": {"role": "assistant"}}]) == "claude_code"
    assert turn_surface([]) == "claude_code"
