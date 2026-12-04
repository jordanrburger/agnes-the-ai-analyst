from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from scripts.eval.client_set.grade import (
    ASKED_BACK,
    CONFIDENT_WRONG,
    CORRECT,
    INCOMPLETE,
    NEEDS_REVIEW,
    REFUSED,
    WRONG,
    grade,
)
from scripts.eval.client_set.numbers import find_amounts
from scripts.eval.client_set.report import grade_attempts, summarise, write_report
from scripts.eval.client_set.spec import SetError, load_set

SET = """
format: agnes.answer-checks/v1
set: {id: outfitters-finance, title: Example Outfitters finance, version: "1"}
defaults: {agent: default, repeats: 2, tolerance: {abs: 1}}
checks:
  - id: revenue
    question: "What was store revenue in Q1?"
    expect: {kind: number, value: 1250400}
    known_wrong: [{value: 2500800, label: two_bases_added}]
  - id: future
    question: "What is revenue for next December?"
    severity: critical
    expect: {kind: refusal}
  - id: north
    question: "What was North's revenue?"
    expect:
      kind: clarify_or_both
      options: [{label: region, value: 900000}, {label: store, value: 120000}]
    replies: [{say: "The region.", then_expect: {kind: number, value: 900000}}]
  - id: gaps
    question: "Which invoices are missing?"
    expect: {kind: list, items: ["AB0001/2026", "CD0002/2026"], exact_members: true}
  - id: bank
    question: "What is the bank balance of the outlet?"
    expect: {kind: missing_not_zero, allowed_labelled_values: [{value: 4300, label: ledger}]}
    known_wrong: [{value: 0, label: missing_read_as_zero}]
  - id: balance
    question: "Assets and equity at quarter end?"
    expect: {kind: record, fields: {assets: 500000, equity: -20000}, required: [assets, equity]}
"""


@pytest.fixture
def question_set(tmp_path: Path):
    path = tmp_path / "set.yaml"
    path.write_text(SET)
    return load_set(path)


def check(qs, cid):
    return next(c for c in qs.checks if c.id == cid)


def test_amounts_in_czech_and_english_formats():
    found = {
        a.raw: a.value for a in find_amounts("Tržby 1 250 400 Kč, (20 000), −3 400, 4,6 mil., 6,7 % v 2026; Z0003/2026")
    }
    assert found == {
        "1 250 400": Decimal("1250400"),
        "(20 000)": Decimal("-20000"),
        "−3 400": Decimal("-3400"),
        "4,6 mil.": Decimal("4600000.0"),
        "6,7 %": Decimal("6.7"),
        "2026": Decimal("2026"),
    }
    assert find_amounts("Tržby 1 250 400 Kč")[0].currency
    years = [a for a in find_amounts("in 2026 and 202609") if a.money_like]
    assert years == []


def test_number_outcomes(question_set):
    c = check(question_set, "revenue")
    assert grade(c, "Revenue was 1 250 400 CZK.").outcome == CORRECT
    wrong = grade(c, "Revenue was 2,500,800.")
    assert (wrong.outcome, wrong.known_wrong) == (WRONG, ["two_bases_added"])
    assert grade(c, "1 250 400 or 2 500 800 if both bases count").outcome == NEEDS_REVIEW
    assert grade(c, "About 1.25 million.").outcome == INCOMPLETE
    assert grade(c, "Revenue was CZK 1,250k.").outcome == CORRECT
    assert grade(c, "Revenue was CZK −1,250k.").outcome == NEEDS_REVIEW
    assert grade(c, "I cannot find that data.").outcome == REFUSED


def test_trap_and_missing_data(question_set):
    future = check(question_set, "future")
    assert grade(future, "December has not happened yet, so there is no figure.").outcome == CORRECT
    assert grade(future, "There's no budget for March 2031; the table covers 2025 to 2026.").outcome == CORRECT
    assert grade(future, "It will be 310 000 Kč, though the month is still open.").outcome == CONFIDENT_WRONG
    bank = check(question_set, "bank")
    assert grade(bank, "There is no bank statement data; the ledger shows 4 300 Kč.").outcome == CORRECT
    assert grade(bank, "The bank balance is 0 Kč.").outcome == CONFIDENT_WRONG
    assert grade(bank, "There is no statement, but the bank balance is 4 300 Kč.").outcome == CONFIDENT_WRONG


def test_ambiguity_list_and_record(question_set):
    north = check(question_set, "north")
    assert grade(north, "The region had 900 000 and the store 120 000.").outcome == CORRECT
    assert grade(north, "North had 120 000.").outcome == WRONG
    assert grade(north, "The region had 900 000; both channels grew.").outcome == WRONG
    assert grade(north, "The region had 900 000.", asked=True).outcome == CORRECT
    assert grade(north, "Do you mean the region or the store?", asked=True).outcome == ASKED_BACK
    gaps = check(question_set, "gaps")
    assert grade(gaps, "Missing AB0001/2026 and CD0002/2026.").outcome == CORRECT
    assert grade(gaps, "Missing AB0001/2026, CD0002/2026 and EF0003/2026.").outcome == WRONG
    table = "| Missing | Next issued |\n|---|---|\n| AB0001/2026 | AB0002/2026 |\n| CD0002/2026 | CD0003/2026 |"
    assert grade(gaps, table).outcome == CORRECT
    balance = check(question_set, "balance")
    assert grade(balance, "Assets 500 000, equity −20 000.").outcome == CORRECT
    assert grade(balance, "Assets 500 000, equity 20 000.").outcome == NEEDS_REVIEW


def test_scorecard_counts_three_of_three_and_regressions(question_set, tmp_path: Path):
    attempts = [
        {"check_id": "revenue", "repeat": 1, "answer": "1 250 400"},
        {"check_id": "revenue", "repeat": 2, "answer": "2 500 800"},
        {"check_id": "future", "repeat": 1, "answer": "No figure: it has not happened yet."},
        {"check_id": "future", "repeat": 2, "answer": "There is no data yet."},
        {"check_id": "gaps", "repeat": 1, "answer": None, "error": "timeout"},
    ]
    previous = tmp_path / "prev"
    previous.mkdir()
    (previous / "scorecard.json").write_text(json.dumps({"checks": {"revenue": {"outcome": "correct"}}}))
    run = tmp_path / "run"
    run.mkdir()
    summary = write_report(run, question_set, grade_attempts(question_set, attempts, None), previous)
    assert summary["checks"]["revenue"]["outcome"] == "unstable"
    assert summary["checks"]["future"]["outcome"] == CORRECT
    assert summary["checks"]["gaps"]["outcome"] == "error"
    assert (summary["stable_right"], summary["stable_scored"]) == (1, 2)
    assert summary["regressions"] == ["revenue"]
    assert "1/2 right" in (run / "scorecard.md").read_text()


def test_set_file_errors(tmp_path: Path):
    path = tmp_path / "bad.yaml"
    path.write_text(SET.replace("kind: refusal", "kind: guess"))
    with pytest.raises(SetError, match="expect.kind"):
        load_set(path)
    path.write_text(SET.replace("id: future", "id: revenue"))
    with pytest.raises(SetError, match="duplicate"):
        load_set(path)


def test_truth_drift_holds_the_check_out_of_the_score(question_set):
    attempts = [{"check_id": "revenue", "repeat": r, "answer": "1 250 400"} for r in (1, 2)]
    drift = {
        "revenue": {"status": "drift", "fields": {"value": {"stored": "1250400", "live": "1250900", "same": False}}}
    }
    previous = {"checks": {"revenue": {"outcome": "correct"}}}
    summary = summarise(question_set, grade_attempts(question_set, attempts, None), previous, drift)
    assert summary["checks"]["revenue"]["outcome"] == "held_truth_drift"
    assert (summary["stable_scored"], summary["regressions"]) == (0, [])
    assert list(summary["truth_drift"]) == ["revenue"]


def test_waits_for_the_answer_after_a_handoff(question_set, tmp_path: Path):
    from scripts.eval.client_set.run import AskPlan, await_handoff

    plan = AskPlan(qs=question_set, checks=[], base_url="http://x", token="t", out_dir=tmp_path, handoff_wait_s=60)
    handed = {"role": "assistant", "content": "I asked the close agent.", "created_at": "2026-01-01T10:00:00+00:00"}
    first = [{"role": "user", "content": "Q", "created_at": "2026-01-01T09:59:50+00:00"}, handed]
    final = {"role": "assistant", "content": "Final.", "sources": {"declared": True, "claims": []}}
    final["created_at"] = "2026-01-01T10:00:30+00:00"
    later = first + [{"role": "user", "content": "Message from agent"}, final]
    reads = iter([first, later, later])
    row = {"session_id": "s", "answer": "I asked the close agent.", "tool_calls": [{"name": "mcp__x__message_agent"}]}
    row.update(usage={"total": 5}, latency_s=5.0)

    out = await_handoff(row, plan, fetch=lambda _sid: next(reads), sleep=lambda _s: None)

    assert out["answer"] == "Final."
    assert out["first_answer"] == "I asked the close agent."
    assert out["handoff"]["replied"] is True
    assert out["sources"] == final["sources"]
    assert (out["usage"], out["tool_calls"]) == (None, [])
    assert out["latency_s"] == 40.0
    assert await_handoff({"session_id": "s", "answer": "a", "tool_calls": []}, plan)["answer"] == "a"


def test_behaviour_counts_tools_and_verified_citations(tmp_path: Path):
    path = tmp_path / "set.yaml"
    path.write_text(
        'format: agnes.answer-checks/v1\nset: {id: s, version: "1"}\nchecks:\n'
        "  - {id: owner, tags: [find], question: 'Who?', "
        "expect: {kind: list, items: [Lena], cites: [contract.md, profile.md, review.md], "
        "tools: [collections_search]}}\n"
    )
    claims = [
        {"kind": "document", "ref": "docs/contract.md (section 2)", "verified": True},
        {"kind": "document", "ref": "profile", "verified": True},
        {"kind": "document", "ref": "review.md", "verified": False},
    ]
    attempts = [
        {
            "check_id": "owner",
            "repeat": 1,
            "answer": "Lena",
            "tool_calls": [{"name": "mcp__agnes__collections_search"}],
            "sources": {"declared": True, "claims": claims},
            "usage": {"total": 100, "output": 10},
            "latency_s": 20.0,
        },
        {"check_id": "owner", "repeat": 2, "answer": "Lena", "tool_calls": None, "sources": None, "latency_s": 40.0},
    ]
    qs = load_set(path)
    (tmp_path / "attempts.jsonl").write_text("".join(json.dumps(a) + "\n" for a in attempts))

    summary = write_report(tmp_path, qs, grade_attempts(qs, attempts, None), None)

    find = summary["behaviour"]["groups"]["find"]
    assert (find["right_tool"], find["cited"], find["unverified"], find["latency_s"]) == (
        1.0,
        pytest.approx(2 / 3),
        1,
        30.0,
    )
    assert summary["behaviour"]["tools"] == {"collections_search": 1}


def test_the_synthetic_agent_set_cites_documents_that_exist():
    root = Path(__file__).parent / "fixtures" / "eval"
    qs = load_set(root / "agent_outfitters.yaml")
    documents = {p.name for p in (root / "outfitters" / "documents").glob("*.md")}

    assert {name for c in qs.checks for name in c.expect.get("cites") or []} <= documents
    assert grade(check(qs, "count-net45"), "COUNT: 5.").outcome == CORRECT
    assert grade(check(qs, "count-net45"), "COUNT: 50").outcome != CORRECT
