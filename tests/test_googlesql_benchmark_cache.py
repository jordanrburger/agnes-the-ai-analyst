from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

if sys.platform not in {"linux", "darwin"}:
    pytest.skip("The local benchmark uses Linux or macOS process accounting and locks", allow_module_level=True)

import fcntl

from scripts.dev import googlesql_benchmark as benchmark


def _checkout(root: Path) -> Path:
    for name in benchmark.INPUTS:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("")
    (root / "scripts/benchmarks/googlesql.py").write_text(
        "from src.googlesql_reading import supported\nassert supported()\n"
    )
    (root / "src/googlesql_reading.py").write_text("def supported():\n    return True\n")
    return root


def test_worktrees_share_success_until_a_project_input_changes(tmp_path, capsys):
    cache = tmp_path / "cache"
    first, second = (_checkout(tmp_path / name) for name in ("first", "second"))
    for root, outcome in ((first, "executed"), (second, "reused")):
        assert benchmark.run(root, cache) == 0
        assert json.loads(capsys.readouterr().out)["result"] == outcome
    (second / "src/googlesql_reading.py").write_text("def supported():\n    return False\n")
    assert benchmark.run(second, cache) != 0
    assert benchmark.run(first, cache) == 0


def test_forced_failure_cannot_leave_a_success_for_the_next_client(tmp_path, capsys):
    root, cache = _checkout(tmp_path / "repo"), tmp_path / "cache"
    (root / "scripts/benchmarks/googlesql.py").write_text("raise SystemExit(7)\n")
    key = benchmark.cache_key(benchmark.snapshot(root))
    cache.mkdir()
    (cache / f"{key}.json").write_text(json.dumps({"key": key, "finished": time.time()}))
    assert benchmark.run(root, cache) == 0
    assert benchmark.run(root, cache, fresh=True) == 7
    assert benchmark.run(root, cache) == 7
    results = [json.loads(line)["result"] for line in capsys.readouterr().out.splitlines()]
    assert results == ["reused", "failed", "failed"]


def test_optional_import_outside_projection_cannot_publish_success(tmp_path):
    root, cache = _checkout(tmp_path / "repo"), tmp_path / "cache"
    (root / "scripts/benchmarks/googlesql.py").write_text(
        "try:\n    import src.optional_mode\nexcept ImportError:\n    pass\n"
    )
    with pytest.raises(ValueError, match="src.optional_mode"):
        benchmark.run(root, cache)


def test_expired_or_malformed_receipt_runs_again(tmp_path, capsys):
    root, cache = _checkout(tmp_path / "repo"), tmp_path / "cache"
    assert benchmark.run(root, cache) == 0
    outcome = json.loads(capsys.readouterr().out)
    receipt = cache / f"{outcome['key']}.json"
    for broken in (json.dumps({"key": outcome["key"], "finished": 0.0}), "{"):
        receipt.write_text(broken)
        assert benchmark.run(root, cache) == 0
        assert json.loads(capsys.readouterr().out)["result"] == "executed"


def test_expired_waiter_cannot_take_a_live_lock(tmp_path):
    path = tmp_path / "lock"
    with path.open("a") as owner, path.open("a") as waiter:
        fcntl.flock(owner, fcntl.LOCK_EX)
        with pytest.raises(benchmark.BenchmarkTimeout):
            benchmark.acquire(waiter.fileno(), deadline=time.monotonic())
        fcntl.flock(owner, fcntl.LOCK_UN)
        benchmark.acquire(waiter.fileno(), deadline=time.monotonic() + 1)
        with pytest.raises(BlockingIOError):
            fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)


def test_timed_out_forced_run_retires_the_previous_success(tmp_path, capsys):
    root, cache = _checkout(tmp_path / "repo"), tmp_path / "cache"
    assert benchmark.run(root, cache) == 0
    with pytest.raises(benchmark.BenchmarkTimeout):
        benchmark.run(root, cache, fresh=True, timeout=0)
    assert benchmark.run(root, cache) == 0
    assert [json.loads(line)["result"] for line in capsys.readouterr().out.splitlines()] == ["executed", "executed"]
