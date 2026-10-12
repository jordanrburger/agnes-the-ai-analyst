from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.bench_memory import dev
from scripts.bench_memory.budget import Budget, BudgetExceeded
from scripts.bench_memory.cost import GenerationLedger


def _judged(question_id: str, correct: bool, dataset: str = "longmemeval") -> dict:
    return {
        "question_id": question_id,
        "dataset": dataset,
        "abstention": False,
        "j": {"correct": correct, "label": "CORRECT" if correct else "WRONG"},
    }


def test_the_budget_refuses_a_call_that_would_pass_the_cap() -> None:
    budget = Budget(max_usd=1.0, ledger=GenerationLedger(), already_spent_usd=0.6)
    estimate = budget.reserve("relay")
    budget.settle("relay", estimate, 0.3)
    assert budget.spent() == pytest.approx(0.9)
    with pytest.raises(BudgetExceeded, match="--max-usd"):
        budget.reserve("relay")


def test_the_budget_learns_the_relay_cost_and_counts_calls_in_flight() -> None:
    budget = Budget(max_usd=100.0, ledger=GenerationLedger())
    first = budget.reserve("relay")
    second = budget.reserve("relay")
    assert budget.reserved_usd == pytest.approx(first + second)
    budget.settle("relay", first, 0.15)
    budget.settle("relay", second, 0.17)
    assert budget.reserved_usd == pytest.approx(0.0)
    assert budget.estimates["relay"] == pytest.approx(0.16, abs=0.05)


def _answered(question_id: str, error: str | None = None) -> dict:
    return {"question_id": question_id, "dataset": "longmemeval", "response": "x", "error": error}


def _arm(run: Path, arm: str, answered: list[dict], judged: list[dict]) -> None:
    (run / arm).mkdir(parents=True, exist_ok=True)
    (run / arm / "answers.jsonl").write_text("".join(json.dumps(r) + "\n" for r in answered))
    (run / arm / "judged.jsonl").write_text("".join(json.dumps(r) + "\n" for r in judged))


def test_baselines_round_trip_through_the_cache_and_skip_notebook_arms(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    first, second = tmp_path / "run-1", tmp_path / "run-2"
    for arm in ("a1", "b1"):
        _arm(first, arm, [_answered("q1")], [_judged("q1", True)])
    assert dev.store_baselines(first, "k", ("a1", "b1"), {"q1"}) == ["a1"]
    assert dev.restore_baselines(second, "k", ("a1", "b1"), {"q1"}) == ["a1"]
    assert (second / "a1" / "judged.jsonl").exists()
    assert not (second / "b1").exists()
    assert dev.restore_baselines(second, "other-key", ("a1",), {"q1"}) == []


def test_an_unfinished_baseline_is_neither_cached_nor_restored_and_a_finished_one_replaces_it(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)
    partial, failed, finished = tmp_path / "partial", tmp_path / "failed", tmp_path / "finished"
    _arm(partial, "a1", [_answered("q1"), _answered("q2")], [_judged("q1", True)])
    _arm(failed, "a1", [_answered("q1"), _answered("q2", error="timeout")], [_judged("q1", True), _judged("q2", False)])
    error_verdict = _judged("q2", False) | {"j": {"correct": False, "label": "ERROR"}}
    _arm(finished, "a1", [_answered("q1"), _answered("q2")], [_judged("q1", True), error_verdict])
    for run in (partial, failed, finished):
        assert dev.store_baselines(run, "k", ("a1",), {"q1", "q2"}) == []
    stale = dev.CACHE_ROOT / "k" / "a1"
    _arm(stale.parent, "a1", [_answered("q1")], [_judged("q1", True)])
    assert dev.restore_baselines(tmp_path / "fresh", "k", ("a1",), {"q1", "q2"}) == []
    with (finished / "a1" / "judged.jsonl").open("a") as handle:
        handle.write(json.dumps(_judged("q2", True)) + "\n")
    assert dev.store_baselines(finished, "k", ("a1",), {"q1", "q2"}) == ["a1"]
    assert dev.restore_baselines(tmp_path / "fresh", "k", ("a1",), {"q1", "q2"}) == ["a1"]
    assert not [p for p in stale.parent.iterdir() if p.name.startswith(".") and p.name != ".lock"]


def test_the_budget_stops_at_the_next_call_once_a_call_costs_more_than_its_estimate() -> None:
    budget = Budget(max_usd=10.0, ledger=GenerationLedger(), already_spent_usd=9.7)
    estimate = budget.reserve("relay")
    budget.settle("relay", estimate, 0.4)
    assert budget.spent() == pytest.approx(10.1)
    with pytest.raises(BudgetExceeded):
        budget.reserve("judge")


def test_the_resume_command_keeps_the_run_inputs_and_replaces_the_run_dir_and_cap() -> None:
    import shlex

    from scripts.bench_memory.__main__ import _parser, resume_command

    command = resume_command(
        [
            "judge",
            "--tier",
            "dev",
            "--arms",
            "b1",
            "--judge-model=judge x",
            "--rejudge",
            "--max-usd",
            "4",
            "--run-dir=old",
        ],
        Path(".bench-runs/dev/new"),
    )
    args = _parser().parse_args(shlex.split(command.replace("HIGHER_CAP", "20"))[3:])
    assert (args.phase, args.tier, args.arms, args.judge_model) == ("judge", "dev", "b1", "judge x")
    assert args.run_dir == Path(".bench-runs/dev/new")
    assert args.rejudge is False
    assert args.max_usd == 20.0


def test_two_dev_runs_started_in_the_same_second_get_their_own_directories(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    runs = [dev.new_run_dir() for _ in range(12)]
    assert len(set(runs)) == 12
    assert sorted(runs, key=lambda run: run.name) == runs


def test_the_trimmed_conversation_is_asked_on_the_date_of_its_last_kept_session(tmp_path: Path, monkeypatch) -> None:
    import dataclasses
    from datetime import UTC, datetime

    from scripts.bench_memory import locomo, longmemeval
    from scripts.bench_memory.items import Item, Question, Session

    sessions = tuple(Session(i, "", datetime(2023, 5, i, tzinfo=UTC), ()) for i in range(1, 4))
    conversation = Item(
        dataset="locomo",
        item_id="conv-26",
        sessions=sessions,
        questions=(Question("q1", "?", "a", "single-hop", "03 May 2023"),),
    )
    lme = Item(dataset="longmemeval", item_id="l1", sessions=(), questions=())
    monkeypatch.setattr(locomo, "download", lambda data_dir: data_dir)
    monkeypatch.setattr(locomo, "load", lambda path: [conversation])
    monkeypatch.setattr(longmemeval, "download", lambda data_dir, variant: data_dir)
    monkeypatch.setattr(longmemeval, "load", lambda path: [lme, dataclasses.replace(lme, item_id="other")])
    manifest = tmp_path / "manifest.yaml"
    manifest.write_text(
        "locomo: {conversation: conv-26, sessions: 2, questions: [q1]}\n"
        "longmemeval: {variant: oracle, questions: [l1]}\n"
    )
    trimmed, kept = dev.load_items(tmp_path, manifest)
    assert len(trimmed.sessions) == 2
    assert trimmed.questions[0].today == "02 May 2023"
    assert kept.item_id == "l1"


def test_the_baseline_key_changes_with_the_models() -> None:
    one = dev.baseline_key(dev.MANIFEST, "answerer-a", "judge-a")
    assert one == dev.baseline_key(dev.MANIFEST, "answerer-a", "judge-a")
    assert one != dev.baseline_key(dev.MANIFEST, "answerer-b", "judge-a")
    assert one != dev.baseline_key(dev.MANIFEST, "answerer-a", "judge-b")


def test_deltas_pair_the_same_questions_and_call_a_small_move_noise() -> None:
    before = {"b1": [_judged(f"q{i}", i < 5) for i in range(10)]}
    after = {"b1": [_judged(f"q{i}", i < 6) for i in range(10)] + [_judged("new", True)]}
    result = dev.deltas(before, after)["b1"]["longmemeval"]
    assert result["n"] == 10
    assert result["delta"] == 10.0
    assert result["noise"] is True


def test_a_clear_move_is_not_noise() -> None:
    before = {"b1": [_judged(f"q{i}", False) for i in range(30)]}
    after = {"b1": [_judged(f"q{i}", True) for i in range(30)]}
    result = dev.deltas(before, after)["b1"]["longmemeval"]
    assert result["delta"] == 100.0
    assert result["noise"] is False


def test_the_previous_run_is_the_latest_earlier_one_with_a_report(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    for name, finished in (("20261001T000000Z", True), ("20261002T000000Z", False), ("20261003T000000Z", True)):
        run = dev.DEV_ROOT / name
        run.mkdir(parents=True)
        if finished:
            (run / "bench.json").write_text("{}")
    assert dev.previous_run(dev.DEV_ROOT / "20261004T000000Z").name == "20261003T000000Z"
    assert dev.previous_run(dev.DEV_ROOT / "20261003T000000Z").name == "20261001T000000Z"
    assert dev.previous_run(dev.DEV_ROOT / "20261001T000000Z") is None


def test_the_committed_manifest_covers_every_category_and_question_type() -> None:
    import yaml

    manifest = yaml.safe_load(dev.MANIFEST.read_text())
    assert manifest["locomo"]["conversation"] == "conv-26"
    assert len(manifest["locomo"]["questions"]) == 21
    assert len(manifest["longmemeval"]["questions"]) == 10
    assert manifest["longmemeval"]["variant"] == "oracle"
    assert len(set(manifest["longmemeval"]["questions"])) == 10
