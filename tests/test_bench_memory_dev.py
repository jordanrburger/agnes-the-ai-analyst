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


def test_baselines_round_trip_through_the_cache_and_skip_notebook_arms(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    first, second = tmp_path / "run-1", tmp_path / "run-2"
    for arm in ("a1", "b1"):
        (first / arm).mkdir(parents=True)
        (first / arm / "judged.jsonl").write_text(json.dumps(_judged("q1", True)) + "\n")
    assert dev.store_baselines(first, "k", ("a1", "b1")) == ["a1"]
    assert dev.restore_baselines(second, "k", ("a1", "b1")) == ["a1"]
    assert (second / "a1" / "judged.jsonl").exists()
    assert not (second / "b1").exists()
    assert dev.restore_baselines(second, "other-key", ("a1",)) == []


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
