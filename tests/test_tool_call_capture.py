from __future__ import annotations

import pytest

from src.tool_call_capture import (
    MalformedTranscript,
    ToolCall,
    bare_tool_name,
    extract_tool_calls,
    extract_tool_results,
)


def test_eval_harness_and_src_share_one_tool_call_type():
    from scripts.eval.records import ToolCall as EvalToolCall
    from scripts.eval.tool_chain import extract_tool_calls as eval_extract

    assert EvalToolCall is ToolCall
    assert eval_extract is extract_tool_calls


def test_parts_give_calls_and_results_in_order():
    messages = [
        {
            "parts": [
                {"type": "text", "text": "Looking."},
                {
                    "type": "tool",
                    "tool": "mcp__agnes__query",
                    "args": {"sql": "SELECT count(*) FROM assignments WHERE is_bench"},
                    "state": "output-available",
                    "result": {"rows": [[4]]},
                },
                {
                    "type": "tool",
                    "tool": "mcp__agnes__knowledge_search",
                    "args": {"query": "bench"},
                    "state": "output-available",
                    "result": {"results": [{"type": "knowledge", "id": "mi_1", "revision": 2}]},
                },
            ]
        }
    ]
    calls = extract_tool_calls(messages)
    assert [(c.name, c.ordinal) for c in calls] == [("mcp__agnes__query", 0), ("mcp__agnes__knowledge_search", 1)]
    results = extract_tool_results(messages)
    assert [r["tool"] for r in results] == ["mcp__agnes__query", "mcp__agnes__knowledge_search"]
    assert bare_tool_name("mcp__agnes__query") == "query"


def test_a_failed_tool_is_not_a_result():
    messages = [{"parts": [{"type": "tool", "tool": "Bash", "args": {}, "state": "output-error", "result": "boom"}]}]
    assert extract_tool_results(messages) == []


def test_an_unreadable_container_is_malformed():
    with pytest.raises(MalformedTranscript):
        extract_tool_calls([{"parts": "nope"}])
