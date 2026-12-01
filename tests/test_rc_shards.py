from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent

spec = importlib.util.spec_from_file_location("rc_shards_under_test", REPO_ROOT / "scripts/rc/shards.py")
assert spec and spec.loader
shards_mod = importlib.util.module_from_spec(spec)
sys.modules["rc_shards_under_test"] = shards_mod
spec.loader.exec_module(shards_mod)

domains_spec = importlib.util.spec_from_file_location("rc_domains_for_shards", REPO_ROOT / "scripts/rc/domains.py")
assert domains_spec and domains_spec.loader
domains_mod = importlib.util.module_from_spec(domains_spec)
sys.modules["rc_domains_for_shards"] = domains_mod
domains_spec.loader.exec_module(domains_mod)


def _shard(shard_id: str, *paths: str, exclusive: bool = False):
    return shards_mod.Shard(shard_id, paths, "remote", exclusive)


def test_every_collected_remote_test_file_belongs_to_exactly_one_shard_and_has_a_domain():
    node_ids = shards_mod.collect_node_ids()
    problems: list[str] = []
    try:
        problems += shards_mod.check(shards_mod.load_shards(), node_ids)
    except shards_mod.ShardError as exc:
        problems.append(str(exc))
    try:
        problems += domains_mod.check(domains_mod.load_domains(), node_ids)
    except domains_mod.DomainError as exc:
        problems.append(str(exc))
    assert not problems, "\n".join(problems)


def test_a_file_in_no_shard_and_a_file_in_two_shards_are_both_reported():
    shards = [
        _shard("a", "tests/remote/test_a.py", "tests/remote/test_both.py"),
        _shard("b", "tests/remote/test_both.py"),
    ]
    nodes = ["tests/remote/test_a.py::t", "tests/remote/test_new.py::t", "tests/remote/test_both.py::t"]
    problems = shards_mod.check(shards, nodes)
    assert "in no shard: tests/remote/test_new.py" in problems
    assert "in 2 shards (a, b): tests/remote/test_both.py" in problems


def test_a_pattern_that_matches_nothing_is_reported():
    problems = shards_mod.check(
        [_shard("a", "tests/remote/test_a.py", "tests/remote/gone_*.py")], ["tests/remote/test_a.py::t"]
    )
    assert problems == ["matches no collected file: a: tests/remote/gone_*.py"]


def test_directory_and_glob_patterns_own_their_files():
    shard = _shard("a", "tests/remote/ui/", "tests/remote/test_x_*.py")
    assert shard.owns("tests/remote/ui/test_pages.py")
    assert shard.owns("tests/remote/test_x_one.py")
    assert not shard.owns("tests/remote/test_y.py")


def test_a_malformed_shard_file_is_refused(tmp_path: Path):
    bad = tmp_path / "shards.yaml"
    bad.write_text("shards:\n  - id: Bad-Id\n    paths: [x]\n    markers: remote\n    exclusive: false\n")
    with pytest.raises(shards_mod.ShardError):
        shards_mod.load_shards(bad)
