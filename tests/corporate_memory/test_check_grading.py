from __future__ import annotations

from src.corporate_memory.check_expect import parse_expect
from src.corporate_memory.check_grading import grade_attempt
from src.tool_call_capture import ToolCall

EXPECT = parse_expect(
    {
        "must_contain": ["is_bench"],
        "must_not_contain": ["zero billable hours"],
        "tables": ["assignments"],
        "metrics": ["staffing/bench_share"],
        "expected_source": {"memory_item": "mi_1"},
    }
)
CALLS = [
    ToolCall("mcp__agnes__query", 0, {"sql": "select count(*) from staffing.ASSIGNMENTS where is_bench"}),
    ToolCall("mcp__agnes__metric_get", 1, {"metric_id": "staffing/bench_share"}),
]


def _grade(answer, calls=CALLS, results=(), delivered=("mi_1",)):
    return grade_attempt(
        EXPECT, answer=answer, tool_calls=calls, tool_results=list(results), delivered_ids=set(delivered)
    )


def test_a_correct_answer_passes():
    grade = _grade("Bench is the IS_BENCH flag: 4 people.")
    assert grade.passed is True
    assert grade.grounded is True


def test_a_forbidden_phrase_fails_even_with_everything_else_right():
    grade = _grade("Bench is is_bench, i.e. zero  billable hours.")
    assert grade.passed is False
    assert grade.missed["must_not_contain"] == ["zero billable hours"]


def test_a_table_must_be_touched_as_a_whole_word():
    calls = [ToolCall("mcp__agnes__query", 0, {"sql": "select * from assignments_archive"}), CALLS[1]]
    assert _grade("is_bench", calls=calls).missed["tables"] == ["assignments"]


def test_a_metric_named_by_a_non_lookup_tool_does_not_count():
    calls = [CALLS[0], ToolCall("mcp__agnes__query", 1, {"sql": "-- staffing/bench_share"})]
    assert _grade("is_bench", calls=calls).missed["metrics"] == ["staffing/bench_share"]


def test_grounding_never_decides_the_verdict():
    grade = _grade("Bench is the is_bench flag.", delivered=())
    assert grade.passed is True
    assert grade.grounded is False


def test_a_retrieved_item_counts_as_grounded():
    results = [{"tool": "mcp__agnes__knowledge_search", "result": {"results": [{"id": "mi_1"}]}}]
    assert _grade("is_bench", results=results, delivered=()).grounded is True


def test_no_expected_source_means_grounding_is_not_measured():
    expect = parse_expect({"must_contain": ["is_bench"], "must_not_contain": [], "tables": [], "metrics": []})
    grade = grade_attempt(expect, answer="is_bench", tool_calls=[], tool_results=[], delivered_ids=set())
    assert grade.passed is True
    assert grade.grounded is None
