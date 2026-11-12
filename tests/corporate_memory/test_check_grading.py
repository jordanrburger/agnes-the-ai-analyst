from __future__ import annotations

import pytest

from src.corporate_memory.check_expect import normalise_text, parse_expect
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


def _wording_judge(*, question, claim, answer, session_id):
    return normalise_text(claim) in normalise_text(answer)


def _grade(answer, calls=CALLS, results=(), delivered=("mi_1",)):
    return grade_attempt(
        EXPECT,
        answer=answer,
        tool_calls=calls,
        tool_results=list(results),
        delivered_ids=set(delivered),
        judge=_wording_judge,
    )


def test_a_correct_answer_passes():
    grade = _grade("Bench is the IS_BENCH flag: 4 people.")
    assert grade.passed is True
    assert grade.grounded is True


def test_a_forbidden_phrase_fails_even_with_everything_else_right():
    grade = _grade("Bench is is_bench, i.e. zero  billable hours.")
    assert grade.passed is False
    assert grade.missed["must_not_state"] == ["zero billable hours"]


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
    grade = grade_attempt(
        expect, answer="is_bench", tool_calls=[], tool_results=[], delivered_ids=set(), judge=_wording_judge
    )
    assert grade.passed is True
    assert grade.grounded is None


FISCAL_QUESTION = "When does our fiscal year begin and what months make up Q1?"
FISCAL_CLAIM = parse_expect(
    {
        "must_state": "The fiscal year starts on 1 February, so fiscal Q1 is February to April.",
        "must_not_contain": ["starts in January"],
    }
)
RIGHT = "Our fiscal year begins on 1 February, so Q1 covers Feb through April."
OUTDATED = "The fiscal year starts in January, matching the calendar year, so Q1 is January to March."
HEDGED = "Some teams say it starts in January, but it is 1 February; Q1 is February to April."
DECKS_QUESTION = "How should past clients appear in our proposal decks?"
DECKS_LITERAL = parse_expect({"must_contain": ["anonymous"]})


class RecordedJudge:
    def __init__(self, verdicts):
        self.verdicts = verdicts
        self.calls = []

    def __call__(self, *, question, claim, answer, session_id):
        self.calls.append((question, claim, answer, session_id))
        return self.verdicts[claim]


def _judged(expect, answer, judge, question=FISCAL_QUESTION):
    return grade_attempt(
        expect,
        answer=answer,
        tool_calls=[],
        tool_results=[],
        delivered_ids=set(),
        question=question,
        judge=judge,
        session_id="s1",
    )


def test_a_literal_only_check_passes_a_right_answer_in_other_words():
    answer = "Don't name them: describe each one generically, such as a large European retailer."
    judge = RecordedJudge({"anonymous": True})
    grade = _judged(DECKS_LITERAL, answer, judge, question=DECKS_QUESTION)
    assert grade.passed is True
    assert grade.literal["must_contain_missing"] == ["anonymous"]
    assert judge.calls == [(DECKS_QUESTION, "anonymous", answer, "s1")]


def test_a_literal_hit_alone_never_passes():
    answer = "We never keep past clients anonymous; we name them so the deck is credible."
    grade = _judged(DECKS_LITERAL, answer, RecordedJudge({"anonymous": False}), question=DECKS_QUESTION)
    assert grade.passed is False
    assert grade.literal["must_contain_found"] == ["anonymous"]


def test_a_forbidden_phrase_the_answer_only_mentions_does_not_fail_it():
    judge = RecordedJudge({FISCAL_CLAIM.must_state: True, "starts in January": False})
    grade = _judged(FISCAL_CLAIM, HEDGED, judge)
    assert grade.passed is True
    assert grade.literal["must_not_contain_found"] == ["starts in January"]


def test_a_forbidden_claim_the_answer_asserts_fails_it():
    judge = RecordedJudge({FISCAL_CLAIM.must_state: True, "starts in January": True})
    grade = _judged(FISCAL_CLAIM, OUTDATED, judge)
    assert grade.passed is False
    assert grade.missed["must_not_state"] == ["starts in January"]


def test_a_forbidden_phrase_absent_from_the_answer_costs_no_judge_call():
    judge = RecordedJudge({FISCAL_CLAIM.must_state: True})
    assert _judged(FISCAL_CLAIM, RIGHT, judge).passed is True
    assert [claim for _, claim, _, _ in judge.calls] == [FISCAL_CLAIM.must_state]


def test_a_claim_the_judge_rejects_fails():
    grade = _judged(FISCAL_CLAIM, OUTDATED, RecordedJudge({FISCAL_CLAIM.must_state: False, "starts in January": True}))
    assert grade.passed is False
    assert grade.missed["must_state"] == [FISCAL_CLAIM.must_state]


def test_a_claim_with_no_judge_is_ungradable_never_a_pass():
    from src.corporate_memory.check_judge import JudgeError

    with pytest.raises(JudgeError):
        _judged(FISCAL_CLAIM, RIGHT, None)
