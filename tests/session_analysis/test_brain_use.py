import json

from src.session_analysis.brain_use import (
    DELIVERED,
    LOOKED_UP,
    RETRIEVED,
    looked_up,
    memory_definitions,
    select,
    summarise,
)
from src.session_analysis.extract import extract_facets
from src.session_analysis.record import Message, ToolResult
from tests.session_analysis.test_extract import _GOOD, FakeExtractor, _record


def _tool(name, args, output="ok", is_error=False):
    return ToolResult(tool_name=name, input=json.dumps(args), output=output, is_error=is_error)


def _arr_conversation(**overrides):
    return _record(
        messages=(Message("user", "What is ARR in Czechia?"), Message("assistant", "ARR in Czechia is 1.2M.")),
        tool_results=(
            _tool(
                "mcp__agnes__metric_get", {"metric_id": "revenue/arr"}, "revenue/arr: sum of active annual contracts"
            ),
            _tool("mcp__agnes__glossary_get", {"term_id": "churn"}, "", is_error=True),
            _tool(
                "mcp__agnes__get_semantic_context",
                {"semantic_type": "metric", "ids": ["Revenue/MRR", "revenue/margin"]},
                '{"results": [{"semantic_type": "metric", "objects": [{"name": "revenue/mrr"}]}]}',
            ),
            _tool("Bash", {"command": "agnes glossary show active-customer"}, "active-customer: bought in 90 days"),
            _tool(
                "mcp__agnes__get_semantic_context",
                {"semantic_type": "metric", "ids": ["METRIC", "REVENUE/MRR"]},
                '{"results": [{"semantic_type": "metric", "mode": "full", "objects": [{"name": "revenue/mrr"}]}]}',
            ),
            _tool("Bash", {"command": "agnes glossary show missing; agnes glossary show other"}, "other: x"),
            _tool("mcp__agnes__query", {"sql": "SELECT sum(arr) FROM contracts WHERE country = 'CZ'"}),
        ),
        **overrides,
    )


def test_lookups_count_only_definitions_that_came_back():
    found = {(d.kind, d.ref, d.how) for d in looked_up(_arr_conversation())}
    assert found == {
        ("metric", "revenue/arr", LOOKED_UP),
        ("metric", "Revenue/MRR", LOOKED_UP),
        ("glossary", "active-customer", LOOKED_UP),
    }


def test_memory_items_count_when_retrieved_or_delivered_and_mentioned():
    record = _arr_conversation()
    items = [
        {"id": "m1", "revision": 2, "title": "ARR excludes trials", "statement": "Trials never count.", "kinds": set()},
        {"id": "m2", "revision": 1, "title": "Holiday calendar", "statement": "Office closed.", "kinds": set()},
        {"id": "m3", "revision": 4, "title": "Unrelated rule", "statement": "x", "kinds": set()},
    ]
    kinds = {"m1": {DELIVERED}, "m2": {DELIVERED}, "m3": {RETRIEVED}}
    found = {(d.ref, d.how, d.revision) for d in memory_definitions(record, items, kinds)}
    assert found == {("m1", DELIVERED, 2), ("m3", RETRIEVED, 4)}


def test_facet_call_judges_definitions_only_when_there_are_some():
    record = _arr_conversation()
    definitions = select(looked_up(record))
    answers = [
        {"definition": f"d{i}", "applies": d.ref == "revenue/arr", "used": d.ref == "revenue/arr", "problem": "none"}
        for i, d in enumerate(definitions, start=1)
    ]
    extractor = FakeExtractor(payload={**_GOOD, "brain_definitions": answers})
    row = extract_facets(record, extractor, model="m", brain_definitions=definitions).to_row()
    call = extractor.calls[0]
    assert "BEGIN BRAIN DEFINITIONS" in call["prompt"] and "contracts WHERE country" in call["prompt"]
    assert "brain_definitions" in call["schema"]["properties"]
    stored = {e["ref"]: e for e in row["brain_definitions"]}
    assert stored["revenue/arr"]["used"] is True and stored["Revenue/MRR"]["applies"] is False

    plain = FakeExtractor()
    assert extract_facets(record, plain, model="m", brain_definitions=()).to_row()["brain_definitions"] == []
    off = FakeExtractor()
    assert extract_facets(record, off, model="m").to_row()["brain_definitions"] is None
    assert plain.calls[0]["prompt"] == off.calls[0]["prompt"]
    assert plain.calls[0]["system"] == off.calls[0]["system"]


def test_summary_counts_used_and_accepted():
    used = {"kind": "metric", "applies": True, "used": True, "problem": "none"}
    corrected = {"kind": "glossary", "applies": True, "used": True, "problem": "user_corrected"}
    not_applying = {"kind": "memory", "applies": False, "used": False, "problem": "none"}
    result = summarise(
        [
            ([used], True, "no_reaction"),
            ([used], True, "frustrated"),
            ([corrected], True, "positive"),
            ([not_applying], True, "positive"),
            ([], True, "positive"),
        ]
    )
    assert (result["analysed"], result["with_definition"], result["used"]) == (5, 3, 3)
    assert (result["used_and_accepted"], result["with_problem"]) == (1, 1)
    assert {r["kind"]: r["used_and_accepted"] for r in result["by_kind"]} == {"metric": 1, "glossary": 0}


def test_prompt_hash_changes_when_a_definition_arrives():
    from src.session_analysis.extract import rendered_prompt_hash

    record = _arr_conversation()
    common = {"knowledge_signals": False, "model": "m", "owner_source": None}
    before = rendered_prompt_hash(record, brain_definitions=(), **common)
    assert before == rendered_prompt_hash(record, **common)
    assert before != rendered_prompt_hash(record, brain_definitions=select(looked_up(record)), **common)


def test_semantic_context_lookup_inside_the_mcp_envelope():
    from src.session_analysis.record import tool_text

    def _mcp_envelope(payload):
        return {"content": [{"type": "text", "text": json.dumps(payload, indent=1)}]}

    payload = {
        "results": [
            {"semantic_type": "metric", "mode": "full", "objects": [{"name": "revenue/arr", "model": "finance"}]},
            {"semantic_type": "dataset", "mode": "full", "objects": [{"name": "orders", "model": "finance"}]},
        ],
        "unknown_types": [],
    }
    record = _record(
        tool_results=(
            ToolResult(
                tool_name="mcp__agnes__get_semantic_context",
                input=json.dumps(
                    {"semantic_type": ["metric", "dataset"], "ids": ["revenue/arr", "revenue/gone", "orders"]}
                ),
                output=tool_text(_mcp_envelope(payload)),
            ),
        )
    )
    assert [(d.kind, d.ref) for d in looked_up(record)] == [("metric", "revenue/arr")]
