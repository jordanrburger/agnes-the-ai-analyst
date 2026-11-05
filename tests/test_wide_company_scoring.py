from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.eval.lock import load_lock
from scripts.eval.verdict import decide
from scripts.eval.wide_company.report import Bar, build_report, compare, render_markdown, settling_run
from scripts.eval.wide_company.scoring import (
    CORRECT,
    HARNESS_FAILED,
    INCOMPLETE,
    NO_ANSWER,
    WRONG,
    Extraction,
    GradedStore,
    MixedArms,
    NameIndex,
    ScoreSettings,
    ScriptedScoreExtractor,
    classify,
    grade,
    load_answers,
    planned_calls,
    row_key,
    score_agreement,
    score_prompt,
    second_sample,
    second_size,
)

FIXTURE = Path(__file__).parent / "fixtures" / "eval" / "outfitters_wide"
LOCK = load_lock(FIXTURE / "protocol.lock")
CASES = yaml.safe_load((FIXTURE / "cases.yaml").read_text(encoding="utf-8"))
BY_ID = {str(c["id"]): c for c in CASES}
HEAD = [str(c["id"]) for c in CASES if c["tier"] != "narrow"]


class Exploding:
    def extract_json(self, *args: Any, **kwargs: Any) -> dict:
        raise AssertionError("a saved extraction should have been reused")


def right_answer(case: Mapping[str, Any]) -> str:
    answer = case["answer"]
    kind = answer["kind"]
    if kind == "list":
        reasons = answer.get("reasons") or {}
        return "\n".join(f"- {i}: {reasons[i]}" if i in reasons else f"- {i}" for i in answer["items"])
    if kind == "groups":
        return "\n".join(f"{k}: {v}" for k, v in answer["groups"].items())
    if kind == "record":
        return "\n".join(f"{k}: {v}" for k, v in answer["fields"].items())
    return f"The answer is {answer['value']}."


def answer_rows(arm: str, right: set[str], *, runs: int = 3) -> list[dict[str, Any]]:
    rows = []
    for case in CASES:
        for run in range(1, runs + 1):
            text = right_answer(case) if case["id"] in right else "The answer is 999999, and that is the full picture."
            tools = [] if arm == "A" else [{"tool": "mcp__host__graph_aggregate", "content": '{"counted": 3}'}]
            row = {"arm": arm, "case_id": case["id"], "run_index": run, "answer": text, "cost_usd": 0.2}
            rows.append({**row, "tool_results": tools})
    return rows


def settings(second: str | None = None) -> ScoreSettings:
    return ScoreSettings("claude-sonnet-5-5", second, 0.2, 7, 2000, 600)


def scored(answers: list[dict[str, Any]], tmp_path: Path) -> list[dict[str, Any]]:
    extractor = ScriptedScoreExtractor()
    store = GradedStore.open(tmp_path / "graded.jsonl")
    return grade(answers, BY_ID, NameIndex(), store, extractor, extractor, settings("claude-opus-5-5"))


def test_classify_sorts_answers_into_the_four_results() -> None:
    count = {"answer": {"kind": "count", "value": 415}}
    number = {"answer": {"kind": "number", "value": 2268416.67, "tolerance": 1.0}}
    listed = {"answer": {"kind": "list", "items": ["Cedarhurst Fasteners Inc", "Other Co"]}}
    names = NameIndex([["Cedarhurst Fasteners Inc", "Cedarhurst Fasteners", "CF-10"]])

    assert classify(count, Extraction(True, False, 415), names).result == CORRECT
    assert classify(count, Extraction(True, True, 38), names).result == INCOMPLETE
    assert classify(count, Extraction(True, False, 38), names).result == WRONG
    assert classify(count, Extraction(True, True, 500), names).result == WRONG
    assert classify(count, Extraction(False), names).result == NO_ANSWER
    assert classify(number, Extraction(True, False, 2270000), names).result == CORRECT
    assert classify(number, Extraction(True, False, 2300000), names).result == WRONG
    assert classify(number, Extraction(True, True, 2000000), names).result == INCOMPLETE
    assert classify(number, Extraction(True, True, 2500000), names).result == WRONG
    assert classify(listed, Extraction(True, False, items=("CF-10", "other co")), names).result == CORRECT
    assert classify(listed, Extraction(True, False, items=("CF-10",)), names).result == WRONG
    assert classify(listed, Extraction(True, True, items=("CF-10",)), names).result == INCOMPLETE


def test_company_wide_number_is_flagged_for_an_asker_who_sees_less() -> None:
    case = {"answer": {"kind": "count", "value": 1}, "company_answer": {"kind": "count", "value": 11}}
    assert classify(case, Extraction(True, False, 11), NameIndex()).saw_more


def test_the_extraction_prompt_never_holds_the_truth() -> None:
    for case in CASES:
        prompt = score_prompt(case, "some answer")
        answer = case["answer"]
        truths = [answer.get("value"), *(answer.get("items") or ()), *(answer.get("fields") or {}).values()]
        truths += [*(answer.get("groups") or ()), *(answer.get("reasons") or {}).values()]
        question = case["question"]
        for truth in truths:
            if truth is not None and str(truth) not in question:
                assert str(truth) not in prompt, case["id"]


def test_a_timed_out_answer_counts_as_no_answer_and_keeps_the_verdict(tmp_path: Path) -> None:
    timed = {"error": "stopped", "error_kind": "time_limit", "answer": ""}
    answers = answer_rows("A", set()) + answer_rows("C", set(HEAD))
    target = next(a for a in answers if a["arm"] == "A" and a["case_id"] == HEAD[0])
    target.update(timed)
    rows = scored(answers, tmp_path)
    row = next(r for r in rows if r["arm"] == "A" and r["case_id"] == HEAD[0] and r["run_index"] == 1)
    assert (row["result"], row["timed_out"]) == (NO_ANSWER, True)
    comparison = compare(rows, "C", "A", HEAD, Bar.from_lock(LOCK.raw))
    assert comparison["missing"] == []
    assert comparison["reading"] == "yes"


def test_a_harness_failure_is_not_scored_and_holds_the_result_back(tmp_path: Path) -> None:
    answers = answer_rows("A", set(), runs=1) + answer_rows("C", set(HEAD), runs=1)
    target = next(a for a in answers if a["arm"] == "A" and a["case_id"] == HEAD[0])
    target.update({"error": "connection reset", "error_kind": "ask_failed", "answer": ""})
    rows = scored(answers, tmp_path)
    assert next(r for r in rows if r["arm"] == "A" and r["case_id"] == HEAD[0])["result"] == HARNESS_FAILED
    report = build_report(rows, CASES, LOCK.raw, {"checked": 5, "agree": 5, "share": 1.0}, 0.0)
    assert report["headline"]["reading"] == "can't tell"
    assert report["comparisons"]["C_vs_A"]["missing"] == [HEAD[0]]
    assert not [r for r in report["results"] if r["lands"] == "yes"]
    assert report["headline"]["settling_run"]["cases"] > 29


def test_a_capture_failed_answer_is_scored_from_its_text_with_its_tools_unknown(tmp_path: Path) -> None:
    case_id = HEAD[0]
    answers = answer_rows("A", set(HEAD), runs=1)
    target = next(a for a in answers if a["case_id"] == case_id)
    target.update({"error": "the transcript could not be read", "error_kind": "capture_failed", "cost_usd": 0.4})
    rows = scored(answers, tmp_path)
    row = next(r for r in rows if r["case_id"] == case_id)
    assert row["result"] == CORRECT
    assert (row["tool_call_count"], row["graph_called"], row["graph_got_result"]) == (None, None, None)
    report = build_report(rows, CASES, LOCK.raw, {"checked": 5, "agree": 5, "share": 1.0}, 0.0)
    assert report["tables"]["A"]["all"]["tools_unknown"] == 1
    assert report["tables"]["A"]["all"]["harness_failed"] == 0


def test_a_time_limit_answer_with_late_text_stays_no_answer_and_its_cost_counts(tmp_path: Path) -> None:
    case = BY_ID[HEAD[0]]
    late = {"error": "stopped at the limit", "error_kind": "time_limit", "answer": right_answer(case), "cost_usd": 0.9}
    answers = [{"arm": "A", "case_id": case["id"], "run_index": 1, "session_id": "s1", **late}]
    store = GradedStore.open(tmp_path / "graded.jsonl")
    rows = grade(answers, BY_ID, NameIndex(), store, Exploding(), None, settings())
    assert (rows[0]["result"], rows[0]["timed_out"], rows[0]["extraction"]) == (NO_ANSWER, True, None)
    report = build_report(rows, CASES, LOCK.raw, {"checked": 0, "agree": 0, "share": None}, 0.0)
    assert report["tables"]["A"]["all"]["cost_usd"] == 0.9


def test_an_ask_failed_answer_with_text_stays_not_scored(tmp_path: Path) -> None:
    case = BY_ID[HEAD[0]]
    failed = {"error": "reset", "error_kind": "ask_failed", "answer": right_answer(case)}
    answers = [{"arm": "A", "case_id": case["id"], "run_index": 1, **failed}]
    store = GradedStore.open(tmp_path / "graded.jsonl")
    rows = grade(answers, BY_ID, NameIndex(), store, Exploding(), None, settings())
    assert (rows[0]["result"], rows[0]["extraction"]) == (HARNESS_FAILED, None)


def test_rescoring_makes_no_model_call_and_a_paid_run_redoes_scripted_extractions(tmp_path: Path) -> None:
    answers = answer_rows("A", set(HEAD), runs=1)
    path = tmp_path / "graded.jsonl"
    first = grade(answers, BY_ID, NameIndex(), GradedStore.open(path), ScriptedScoreExtractor(), None, settings())
    again = grade(answers, BY_ID, NameIndex(), GradedStore.open(path), Exploding(), None, settings())
    assert [r["result"] for r in first] == [r["result"] for r in again]
    with pytest.raises(AssertionError):
        grade(answers, BY_ID, NameIndex(), GradedStore.open(path), Exploding(), None, settings(), "claude-sonnet-5-5")
    changed = {**BY_ID, HEAD[0]: {**BY_ID[HEAD[0]], "question": "A different question?"}}
    with pytest.raises(AssertionError):
        grade(answers, changed, NameIndex(), GradedStore.open(path), Exploding(), None, settings())


def test_second_judge_plan_counts_this_runs_sample_not_earlier_results(tmp_path: Path) -> None:
    answers = answer_rows("A", set(HEAD), runs=1)
    store = GradedStore.open(tmp_path / "graded.jsonl")
    two_judges = settings("claude-opus-5-5")
    grade(answers[:20], BY_ID, NameIndex(), store, ScriptedScoreExtractor(), ScriptedScoreExtractor(), two_judges)
    _, second, _ = planned_calls(answers, BY_ID, store, two_judges, "scripted")
    sample = second_sample(answers, two_judges)
    already = {k for k, r in store.rows.items() if r.get("second_extraction")}
    assert second == len(set(sample) - already)
    rows = grade(answers, BY_ID, NameIndex(), store, ScriptedScoreExtractor(), ScriptedScoreExtractor(), two_judges)
    assert score_agreement(rows, BY_ID, NameIndex())["repeatability_only"] is True


class FailsOnHalf(ScriptedScoreExtractor):
    def extract_json(self, prompt: str, *args: Any, **kwargs: Any) -> dict:
        if HEAD.index(next(c for c in HEAD if BY_ID[c]["question"] in prompt)) % 2:
            raise ValueError("unreadable")
        return super().extract_json(prompt, *args, **kwargs)


def test_an_unreadable_first_claim_never_takes_a_second_judge_slot(tmp_path: Path) -> None:
    answers = [a for a in answer_rows("A", set(HEAD), runs=1) if a["case_id"] in HEAD]
    two_judges = settings("claude-opus-5-5")
    store = GradedStore.open(tmp_path / "graded.jsonl")
    _, planned, _ = planned_calls(answers, BY_ID, store, two_judges, "scripted")
    rows = grade(answers, BY_ID, NameIndex(), store, FailsOnHalf(), ScriptedScoreExtractor(), two_judges)
    readable = [r for r in rows if r["extraction"]]
    checked = [r for r in rows if r["second_extraction"]]
    assert all(r["extraction"] for r in checked)
    assert len(checked) == second_size(len(readable), two_judges)
    assert len(checked) <= planned

    smaller = ScoreSettings("claude-sonnet-5-5", "claude-opus-5-5", 0.05, 7, 2000, 600)
    retried = grade(answers, BY_ID, NameIndex(), store, ScriptedScoreExtractor(), ScriptedScoreExtractor(), smaller)
    sample = set(second_sample(answers, smaller, {row_key(r) for r in retried if r["extraction"]}))
    agreement = score_agreement(retried, BY_ID, NameIndex())
    assert agreement["checked"] == len(sample)
    assert {row_key(r) for r in retried if r["in_second_sample"]} == sample
    assert any(r["second_extraction"] and not r["in_second_sample"] for r in retried)


def test_checkpoint_rows_load_like_answer_rows(tmp_path: Path) -> None:
    path = tmp_path / "checkpoint.jsonl"
    path.write_text(
        '{"type":"header","identity":{}}\n'
        '{"type":"answer","key":["baseline","c1",1],"settled":false,"fields":{"arm":"baseline","case_id":"c1","run_index":1,"answer":"x","cost_usd":0.0}}\n'
        '{"type":"update","key":["baseline","c1",1],"settled":true,"fields":{"cost_usd":0.4}}\n'
        '{"type":"answer","key":["candidate","c1",1],"settled":true,"fields":{"arm":"candidate","case_id":"c1","run_index":1,"answer":"y"}}\n'
    )
    rows = load_answers(path, "A", source_arm="baseline")
    assert [(r["arm"], r["answer"], r["cost_usd"]) for r in rows] == [("A", "x", 0.4)]
    with pytest.raises(MixedArms):
        load_answers(path, "A")


def test_verdict_takes_separate_yes_and_no_bars_and_leaves_one_bar_callers_alone() -> None:
    diffs = [0.1] * 30
    assert decide(diffs, bar=0.15, resamples=200, seed=1, next_test="n").verdict == "does_not_earn"
    assert decide(diffs, bar=0.15, no_below=0.05, resamples=200, seed=1, next_test="n").verdict == "inconclusive"
    assert decide(diffs, bar=0.05, no_below=0.2, resamples=200, seed=1, next_test="n").verdict == "earns"


def test_room_check_report_stops_at_the_line_and_says_what_next(tmp_path: Path) -> None:
    high = {c for c in HEAD[: int(len(HEAD) * 0.8)]}
    rows = scored(answer_rows("A", high, runs=1), tmp_path / "high")
    report = build_report(rows, CASES, LOCK.raw, {"checked": 5, "agree": 5, "share": 1.0}, 0.0)
    assert report["room_check"]["decision"] == "stop"
    render_markdown(report)

    low = {c for c in HEAD[: int(len(HEAD) * 0.3)]}
    answers = answer_rows("A", low, runs=1)
    rows = scored(answers, tmp_path / "low")
    report = build_report(rows, CASES, LOCK.raw, {"checked": 5, "agree": 5, "share": 1.0}, 0.0)
    assert report["room_check"]["decision"] == "go_on"

    failed = next(a for a in answers if a["case_id"] == HEAD[-1])
    failed.update({"error": "reset", "error_kind": "ask_failed", "answer": ""})
    rows = scored(answers, tmp_path / "failed")
    report = build_report(rows, CASES, LOCK.raw, {"checked": 5, "agree": 5, "share": 1.0}, 0.0)
    assert report["room_check"]["decision"] == "rerun_first"


def test_comparison_report_names_the_row_and_can_tell_a_yes_from_a_no(tmp_path: Path) -> None:
    half = set(HEAD[: len(HEAD) // 2])
    rows = scored(answer_rows("A", half) + answer_rows("C", set(HEAD)), tmp_path / "yes")
    report = build_report(rows, CASES, LOCK.raw, {"checked": 5, "agree": 5, "share": 1.0}, 0.0)
    assert report["headline"]["reading"] == "yes"
    assert report["comparisons"]["C_vs_A_covered"]["cases"] == 12
    render_markdown(report)

    rows = scored(answer_rows("A", set(HEAD)) + answer_rows("C", set(HEAD)), tmp_path / "no")
    report = build_report(rows, CASES, LOCK.raw, {"checked": 5, "agree": 5, "share": 1.0}, 0.0)
    assert report["headline"]["reading"] == "no"
    landed = [r["result"] for r in report["results"] if r["lands"] == "yes"]
    assert landed == ["A about level with C at all tiers"]


def test_settling_run_prices_the_larger_run_from_measured_cost() -> None:
    bar = Bar.from_lock(LOCK.raw)
    run = settling_run({"gap": 0.1, "cases": 30, "sd": 0.4}, bar, 0.25)
    assert run["cases"] == 62
    assert run["extra_answers"] == 192
    assert run["cost_usd"] == 48.0
