from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from scripts.eval.checks import ERROR_ASK_FAILED, ERROR_SPEND_LIMIT, CheckRefused
from scripts.eval.lock import load_lock
from scripts.eval.wide_company.generate import write_fixture
from scripts.eval.wide_company.plain import (
    PlainCall,
    PlainRequest,
    PlainResult,
    PlainStopped,
    offered_tools,
    parse_stream,
    run_plain,
    visible_documents,
)
from scripts.eval.wide_company.scoring import NameIndex, ScriptedScoreExtractor, classify, extract
from scripts.eval.wide_company.test_a import (
    AGNES_BETTER,
    CANT_TELL_JUDGE,
    CLAUDE_BETTER,
    LEVEL,
    Protocol,
    build_test_a_report,
    check_controls,
    control_answers,
)
from scripts.eval.wide_company.world import load_truth

FIXTURE = Path(__file__).parent / "fixtures" / "eval" / "outfitters_wide"
PROTOCOL = Protocol.load(Path(__file__).parent / "fixtures" / "eval" / "test_a" / "protocol.yaml")
CASES = yaml.safe_load((FIXTURE / "cases.yaml").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def company(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("wide") / "outfitters_wide"
    return write_fixture(out).path


def _events(*events: dict[str, Any]) -> list[str]:
    return [json.dumps(e) for e in events]


def test_parse_stream_reads_the_answer_cost_and_tool_calls() -> None:
    result = parse_stream(
        _events(
            {"type": "system", "subtype": "init", "session_id": "s1"},
            {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Grep", "input": {"p": 1}}]}},
            {"type": "result", "subtype": "success", "is_error": False, "result": "42", "total_cost_usd": 0.5},
        )
    )
    assert (result.answer, result.cost_usd, result.session_id, result.error) == ("42", 0.5, "s1", None)
    assert [c.name for c in result.tool_calls] == ["Grep"]


def test_parse_stream_marks_a_budget_stop_and_a_missing_result() -> None:
    stopped = parse_stream(
        _events({"type": "result", "subtype": "error_max_budget_usd", "is_error": True, "total_cost_usd": 6.1})
    )
    assert (stopped.error_kind, stopped.cost_usd, stopped.answer) == (ERROR_SPEND_LIMIT, 6.1, "")
    assert parse_stream(_events({"type": "system"})).error_kind == ERROR_ASK_FAILED


def test_plain_arm_keeps_each_answer_and_stops_before_an_answer_could_pass_the_cap(
    company: Path, tmp_path: Path
) -> None:
    seen: list[PlainCall] = []

    def runner(call: PlainCall) -> PlainResult:
        seen.append(call)
        return PlainResult(answer="There are 3.", cost_usd=2.0)

    request = PlainRequest(
        lock=company,
        tiers=("medium",),
        max_usd=10.0,
        answer_budget_usd=5.0,
        out=tmp_path / "plain",
        workspace_root=tmp_path / "workspaces",
        per_tier=4,
        sample_seed=1,
    )
    with pytest.raises(PlainStopped):
        run_plain(request, runner=runner, log=lambda _: None)
    assert len(seen) == 2
    lock = load_lock(company)
    asker = next(
        c["asker"] for c in yaml.safe_load(lock.file("cases").read_text()) if c["question"] == seen[0].question
    )
    allowed = {p.name for p in visible_documents(lock, asker)}
    given = {p.name for p in (seen[0].workspace / "documents").iterdir()}
    index = [json.loads(line) for line in lock.file("document_index").read_text().splitlines() if line]
    assert given == allowed and 0 < len(given) < len(index)
    resumed = run_plain(request.__class__(**{**request.__dict__, "max_usd": 20.0}), runner=runner, log=lambda _: None)
    assert (resumed["answers"], resumed["asked_now"], len(seen)) == (4, 2, 4)
    over = request.__class__(**{**request.__dict__, "out": tmp_path / "over", "max_usd": 7.0})
    with pytest.raises(PlainStopped, match="passed the"):
        run_plain(over, runner=lambda call: PlainResult(answer="3", cost_usd=7.5), log=lambda _: None)


def test_planted_controls_read_as_planted_with_the_scripted_reader(company: Path) -> None:
    lock = load_lock(company)
    names = NameIndex.from_world(load_truth(lock.file("truth"), int(lock.raw["seed"])))
    cases = yaml.safe_load(lock.file("cases").read_text(encoding="utf-8"))
    by_id = {str(c["id"]): c for c in cases}
    controls = control_answers(cases)
    rows = []
    for control in controls:
        case = by_id[control["case_id"]]
        extraction = extract(ScriptedScoreExtractor(), case, control["answer"])
        assert extraction is not None
        scored = classify(case, extraction, names)
        rows.append({**control, "result": scored.result, "right_value": scored.right_value})
    assert check_controls(rows, controls)["misread"] == []
    rows[2] = {**rows[2], "result": "correct", "right_value": True}
    assert len(check_controls(rows, controls)["misread"]) == 1


def _rows(arm: str, rights: dict[str, list[bool]], cost: float) -> list[dict[str, Any]]:
    return [
        {
            "arm": arm,
            "case_id": case,
            "run_index": i + 1,
            "result": "correct" if right else "confident_wrong",
            "right_value": right,
            "cost_usd": cost,
        }
        for case, runs in rights.items()
        for i, right in enumerate(runs)
    ]


HEAD = [str(c["id"]) for c in CASES if c["tier"] in ("medium", "wide")]
AGREED = {"checked": 10, "agree": 10, "share": 1.0}
CLEAN = {"planted": 24, "misread": []}


@pytest.mark.parametrize(
    ("agnes_right", "plain_right", "reading"),
    [(HEAD, HEAD[:10], AGNES_BETTER), (HEAD, HEAD, LEVEL), (HEAD[:5], HEAD, CLAUDE_BETTER)],
)
def test_reading_follows_the_paired_gap(agnes_right: list[str], plain_right: list[str], reading: str) -> None:
    agnes = _rows("C", {c: [c in agnes_right] * 2 for c in HEAD}, 0.5)
    plain = _rows("P", {c: [c in plain_right] * 2 for c in HEAD}, 3.0)
    report = build_test_a_report(agnes + plain, CASES, PROTOCOL, AGREED, controls=CLEAN)
    assert report["reading"] == reading
    assert report["cost"]["agnes_cheaper"] is (reading != CLAUDE_BETTER)


def test_a_misread_control_or_a_missing_check_holds_the_reading_back() -> None:
    rows = _rows("C", {c: [True, True] for c in HEAD}, 0.5) + _rows("P", {c: [False, False] for c in HEAD}, 3.0)
    misread = {"planted": 24, "misread": ["x"]}
    assert build_test_a_report(rows, CASES, PROTOCOL, AGREED, controls=misread)["reading"] == CANT_TELL_JUDGE
    unchecked = build_test_a_report(rows, CASES, PROTOCOL, AGREED)
    assert unchecked["reading"] == "cant_tell" and unchecked["blocks"]


def test_offered_tools_reads_the_session_start_and_a_home_workspace_is_refused(tmp_path: Path) -> None:
    lines = _events({"type": "system", "subtype": "init", "tools": ["Read", "Glob"]}, {"type": "result"})
    assert offered_tools(lines) == ["Glob", "Read"]
    assert offered_tools(_events({"type": "result"})) is None
    request = PlainRequest(
        lock=FIXTURE / "protocol.lock",
        tiers=("medium",),
        max_usd=1.0,
        answer_budget_usd=1.0,
        out=tmp_path / "plain",
        workspace_root=Path.home() / "agnes-test-a-workspaces",
    )
    with pytest.raises(CheckRefused, match="home folder"):
        run_plain(request, runner=lambda call: PlainResult(answer="", cost_usd=0.0), log=lambda _: None)
