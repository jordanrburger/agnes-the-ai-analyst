from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.bench_memory import report
from scripts.bench_memory.items import Item, Question
from scripts.bench_memory.run import Settings, verdict_key


def _row(question_id: str, kind: str, correct: bool, *, abstention: bool = False, question: str = "") -> dict:
    return {
        "dataset": "locomo",
        "item_id": "conv-x",
        "question_id": question_id,
        "kind": kind,
        "category_code": 5 if abstention else 4,
        "abstention": abstention,
        "question": question or "What did Ana adopt?",
        "gold": "a cat",
        "response": "a cat" if correct else "unknown",
        "error": None,
        "context_chars": 100,
        "f1": 1.0 if correct else 0.0,
        "j": {"correct": correct, "label": "CORRECT" if correct else "WRONG", "reasoning": ""},
    }


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        tier="regression",
        data_dir=tmp_path,
        run_dir=tmp_path / "run",
        instance_dir=tmp_path,
        base_url="http://127.0.0.1:1",
        admin_token="",
        answerer_model="answerer",
        judge_model="judge",
        workers=1,
        pool_size=1,
        relay_timeout_s=1.0,
        arms=("b1",),
    )


def _write(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


def test_headline_excludes_adversarial_and_reports_outcomes_and_subjects(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    item = Item(
        dataset="locomo",
        item_id="conv-x",
        sessions=(),
        questions=(Question("q1", "What did Ana adopt?", "a cat", "single-hop", "today"),),
        owner="Ana",
        partner="Ben",
    )
    rows = [
        _row("q1", "single-hop", True),
        _row("q2", "single-hop", False, question="What did Ben paint?"),
        _row("q3", "adversarial", True, abstention=True),
    ]
    rows[0]["strict"] = {"correct": False, "label": "NO", "reasoning": ""}
    rows[1]["strict"] = {"correct": False, "label": "NO", "reasoning": ""}
    _write(settings.run_dir / "b1" / "judged.jsonl", rows)
    _write(
        settings.run_dir / "b1" / "diagnosis.jsonl",
        [
            {"question_id": "q1", "outcome": "correct", "verdict_key": verdict_key(rows[0])},
            {"question_id": "q2", "outcome": "never written", "verdict_key": verdict_key(rows[1])},
            {"question_id": "q3", "outcome": "stale", "verdict_key": "an older verdict"},
        ],
    )
    result = report.build(settings, [item], None)
    locomo = result["arms"]["b1"]["locomo"]
    assert locomo["headline"]["n"] == 2
    assert locomo["headline"]["j"] == 50.0
    assert locomo["headline"]["strict"] == 0.0 and locomo["headline"]["strict_n"] == 2
    assert locomo["by_kind"]["adversarial"]["strict"] is None
    assert locomo["by_kind"]["adversarial"]["j"] == 100.0
    assert locomo["by_subject"]["about the notebook owner"]["j"] == 100.0
    assert locomo["by_subject"]["about the conversation partner"]["j"] == 0.0
    assert locomo["outcomes"] == {"correct": 1, "never written": 1}
    rendered = report.markdown(result)
    assert "B1 Memory Notes, neutral relay" in rendered
    assert "never written" in rendered


def test_interval_brackets_the_accuracy() -> None:
    rows = [_row(f"q{i}", "single-hop", i % 2 == 0) for i in range(40)]
    low, high = report._interval(rows)
    assert low <= 50.0 <= high

    by_conversation = [{**row, "item_id": f"conv-{row['j']['correct']}"} for row in rows]
    assert report._interval(by_conversation) == [0.0, 100.0]


def test_item_directories_stay_inside_the_run_directory(tmp_path: Path) -> None:
    import pytest

    from scripts.bench_memory.run import _item_dir

    settings = _settings(tmp_path)
    escaped = Item(dataset="longmemeval", item_id="../../etc", sessions=(), questions=())
    directory = _item_dir(settings, "b1", escaped)
    assert directory.is_relative_to((settings.run_dir / "b1" / "items").resolve())
    assert directory.name == "_.._etc"
    with pytest.raises(ValueError, match="unusable"):
        _item_dir(settings, "b1", Item(dataset="longmemeval", item_id="..", sessions=(), questions=()))


def test_only_rows_from_the_current_notebook_are_reported(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    item = Item(
        dataset="locomo",
        item_id="conv-x",
        sessions=(),
        questions=(Question("q2", "What did Ana adopt?", "a cat", "single-hop", "today"),),
        owner="Ana",
        partner="Ben",
    )
    notebook_dir = settings.run_dir / "b1" / "items" / "locomo" / "conv-x"
    notebook_dir.mkdir(parents=True)
    (notebook_dir / "notebook.json").write_text(json.dumps({"shadowed_notes": 0, "notebook_id": "current"}))
    stale = _row("q1", "single-hop", False) | {"notebook_id": "older"}
    fresh = _row("q2", "single-hop", True) | {"notebook_id": "current"}
    _write(settings.run_dir / "b1" / "judged.jsonl", [stale, fresh])
    headline = report.build(settings, [item], None)["arms"]["b1"]["locomo"]["headline"]
    assert headline["n"] == 1
    assert headline["j"] == 100.0


def test_a_stale_row_written_after_the_current_one_does_not_hide_it(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    item = Item(
        dataset="locomo",
        item_id="conv-x",
        sessions=(),
        questions=(Question("q1", "What did Ana adopt?", "a cat", "single-hop", "today"),),
        owner="Ana",
        partner="Ben",
    )
    notebook_dir = settings.run_dir / "b1" / "items" / "locomo" / "conv-x"
    notebook_dir.mkdir(parents=True)
    (notebook_dir / "notebook.json").write_text(json.dumps({"shadowed_notes": 0, "notebook_id": "current"}))
    current = _row("q1", "single-hop", True) | {"notebook_id": "current"}
    stale = _row("q1", "single-hop", False) | {"notebook_id": "older"}
    _write(settings.run_dir / "b1" / "judged.jsonl", [current, stale])
    headline = report.build(settings, [item], None)["arms"]["b1"]["locomo"]["headline"]
    assert headline["n"] == 1
    assert headline["j"] == 100.0


def test_a_stale_diagnosis_written_after_the_matching_one_does_not_hide_it(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    item = Item(
        dataset="locomo",
        item_id="conv-x",
        sessions=(),
        questions=(Question("q1", "What did Ana adopt?", "a cat", "single-hop", "today"),),
        owner="Ana",
        partner="Ben",
    )
    row = _row("q1", "single-hop", False)
    _write(settings.run_dir / "b1" / "judged.jsonl", [row])
    _write(
        settings.run_dir / "b1" / "diagnosis.jsonl",
        [
            {"question_id": "q1", "outcome": "never written", "verdict_key": verdict_key(row)},
            {"question_id": "q1", "outcome": "written, not used", "verdict_key": "an older verdict"},
        ],
    )
    assert report.build(settings, [item], None)["arms"]["b1"]["locomo"]["outcomes"] == {"never written": 1}


def test_a_judge_error_in_this_run_is_not_counted_as_a_decline(tmp_path: Path, monkeypatch) -> None:
    from scripts.bench_memory import dev

    monkeypatch.chdir(tmp_path)
    previous = dev.DEV_ROOT / "20261001T000000Z"
    _write(previous / "b1" / "judged.jsonl", [_row("q1", "single-hop", True), _row("q2", "single-hop", True)])
    (previous / "bench.json").write_text("{}")
    settings = _settings(tmp_path)
    settings.run_dir = dev.DEV_ROOT / "20261002T000000Z"
    failed = _row("q2", "single-hop", False) | {"j": {"correct": False, "label": "ERROR", "reasoning": ""}}
    result = report._vs_previous(settings, {"b1": [_row("q1", "single-hop", True), failed]})
    assert result["arms"]["b1"]["locomo"]["n"] == 1
    assert result["arms"]["b1"]["locomo"]["delta"] == 0.0


def test_judge_audit_is_blind_and_scores_both_judges_against_the_auditor(tmp_path: Path) -> None:
    import csv

    from scripts.bench_memory import audit

    rows = [_row(f"q{i}", "single-hop", i < 6) for i in range(10)]
    for i, row in enumerate(rows):
        row["strict"] = {"correct": i < 3, "label": "YES" if i < 3 else "NO", "reasoning": ""}
    rows.append(_row("q10", "adversarial", True, abstention=True) | {"strict": None})
    rows = [row | {"notebook_id": "current"} for row in rows]
    rows.append(rows[0] | {"question_id": "q99", "notebook_id": "an earlier ingest"})
    _write(tmp_path / "b1" / "judged.jsonl", rows)
    meta = tmp_path / "b1" / "items" / "locomo" / "conv-x" / "notebook.json"
    meta.parent.mkdir(parents=True)
    meta.write_text(json.dumps({"notebook_id": "current"}))
    assert "q99" not in {r["question_id"] for r in audit._candidates(tmp_path)}

    sheet = audit.sample(tmp_path, tmp_path / "audit", n=4, seed=0)
    filled = list(csv.DictReader(sheet.open()))
    assert set(filled[0]) == set(audit.SHEET_FIELDS)
    key = {r["audit_id"]: r for r in map(json.loads, (tmp_path / "audit" / audit.KEY).read_text().splitlines())}
    assert sum(r["j"] != r["strict"] for r in key.values()) == 2
    for row in filled:
        row["human"] = "c" if key[int(row["audit_id"])]["strict"] else "w"
    with sheet.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=audit.SHEET_FIELDS)
        writer.writeheader()
        writer.writerows(filled)

    result = audit.score(tmp_path / "audit")
    assert result["audited"] == 4
    assert result["strict"]["agree"] == 100.0
    assert result["j"]["accepted_wrong"] == 2


def test_a_failed_strict_judge_keeps_the_j_verdict() -> None:
    from scripts.bench_memory.run import locomo_verdicts

    class Judge:
        def extract_json(self, prompt: str, **kwargs: object) -> dict:
            if kwargs["schema_name"] == "verdict":
                raise TimeoutError("strict judge timed out")
            return {"label": "CORRECT", "reasoning": "same pet"}

    judged = _row("q1", "single-hop", True) | locomo_verdicts(Judge(), _row("q1", "single-hop", True))
    assert judged["j"]["label"] == "CORRECT"
    assert judged["strict"]["label"] == "ERROR"
    assert report._score([judged])["j"] == 100.0 and report._score([judged])["strict_errors"] == 1


def test_a_workspace_usage_limit_stops_the_run_instead_of_scoring_errored_rows(tmp_path: Path, monkeypatch) -> None:
    import anthropic
    import httpx2

    from scripts.bench_memory import run
    from scripts.bench_memory.refusal import ProviderRefused

    usage_limit = {
        "type": "error",
        "error": {
            "type": "invalid_request_error",
            "message": "You have reached your specified workspace API usage limits. "
            "You will regain access on 2026-11-01 at 00:00 UTC.",
        },
    }
    outcomes = iter(["ok", "ok", "limit", "ok"])
    requests: list[str] = []

    def provider(request: httpx2.Request) -> httpx2.Response:
        requests.append(request.url.path)
        if next(outcomes, "limit") == "limit":
            return httpx2.Response(400, json=usage_limit)
        text = json.dumps({"answer": "a cat", "verdict": "yes"})
        return httpx2.Response(
            200,
            json={
                "id": f"msg_{len(requests)}",
                "type": "message",
                "role": "assistant",
                "model": "claude-test",
                "content": [{"type": "text", "text": text}],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 1, "output_tokens": 1},
            },
        )

    real_client = anthropic.Anthropic
    monkeypatch.setattr(
        anthropic,
        "Anthropic",
        lambda api_key: real_client(
            api_key=api_key, max_retries=0, http_client=httpx2.Client(transport=httpx2.MockTransport(provider))
        ),
    )
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    questions = tuple(
        Question(f"q{i}", "What did Ana adopt?", "a cat", "single-session-user", "2023/05/20") for i in range(6)
    )
    items = [Item(dataset="longmemeval", item_id="lme-1", sessions=(), questions=questions)]
    settings = _settings(tmp_path)

    with pytest.raises(ProviderRefused, match="usage limits"):
        run.answer(settings, items, "a0")
    answers = run.read_jsonl(settings.run_dir / "a0" / "answers.jsonl")
    assert [r["question_id"] for r in answers] == ["q0", "q1"]
    assert not any(r["error"] for r in answers)
    assert len(requests) == 3

    with pytest.raises(ProviderRefused, match="usage limits"):
        run.judge(settings, "a0")
    assert [r["question_id"] for r in run.read_jsonl(settings.run_dir / "a0" / "judged.jsonl")] == ["q0"]

    headline = report.build(settings, items, None)["arms"]["a0"]["longmemeval"]["headline"]
    assert headline["j"] is None
    assert report._cell(headline) == "incomplete (5 of 6 errored)"


def test_notes_are_paired_against_keyword_search_on_the_questions_both_answered() -> None:
    search = [_row(f"q{i}", "single-hop", True) for i in range(30)] + [_row("adv", "adversarial", True, abstention=True)]
    failed = {**_row("q0", "single-hop", False), "j": {"correct": False, "label": "ERROR", "reasoning": ""}}
    notes = [failed] + [_row(f"q{i}", "single-hop", i % 3 == 0) for i in range(1, 30)] + [_row("only-notes", "single-hop", True)]
    result = report.vs_keyword_search({"a2": search, "b1": notes})
    locomo = result["b1"]["locomo"]
    assert locomo["n"] == 29
    assert locomo["keyword_search"] == 100.0 and locomo["notes"] == 31.0
    assert locomo["delta"] == -69.0 and locomo["beyond_chance"] is True
    assert locomo["ci95"][1] < 0
    level = report.vs_keyword_search({"a2": search, "b1": search})["b1"]["locomo"]
    assert level["delta"] == 0.0 and level["beyond_chance"] is False


@pytest.mark.parametrize(("e2e_partner_correct", "met"), [(False, False), (True, True)])
def test_capture_bar_reads_the_partner_check_from_notes_plus_search(
    tmp_path: Path, e2e_partner_correct: bool, met: bool
) -> None:
    settings = _settings(tmp_path)
    item = Item(dataset="locomo", item_id="conv-x", sessions=(), questions=(), owner="Ana", partner="Ben")
    partner = "What did Ben paint?"
    arms = {
        "a1": (True, True),
        "b1i": (True, False),
        "b2": (True, False),
        "b2e2e": (True, e2e_partner_correct),
    }
    for arm, (owner_correct, partner_correct) in arms.items():
        rows = [
            _row("q1", "temporal", owner_correct),
            _row("q2", "single-hop", owner_correct),
            _row("q3", "single-hop", partner_correct, question=partner),
        ]
        _write(settings.run_dir / arm / "judged.jsonl", rows)
    bar = report.build(settings, [item], None)["capture_bar"]
    assert bar["share"]["met"] is True
    assert bar["time"]["met"] is True
    assert bar["partner"]["b2"] == 0.0
    assert bar["partner"]["met"] is met
    assert bar["met"] is met
