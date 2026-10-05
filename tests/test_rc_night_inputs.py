from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


ni = _load("rc_night_inputs_under_test", "scripts/rc/night_inputs.py")

GOOD = {
    "night": "2026-10-02",
    "candidate_tag": "stable-2026.10.3",
    "candidate_digest": "sha256:" + "a" * 64,
    "candidate_commit": "0123456789abcdef0123456789abcdef01234567",
}


def test_good_inputs_pass():
    assert ni.problems(**GOOD) == []


def test_night_alone_is_enough_for_the_baseline():
    assert ni.problems(night="2026-10-02", candidate_tag=None, candidate_digest=None, candidate_commit=None) == []


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("night", "2026-10-2", "YYYY-MM-DD"),
        ("night", "2026-02-30", "calendar date"),
        ("night", "2026-10-02; rm -rf /", "YYYY-MM-DD"),
        ("candidate_tag", "stable-2026.10", "build tag"),
        ("candidate_tag", "Stable-2026.10.3", "build tag"),
        ("candidate_digest", "sha256:" + "A" * 64, "64 lowercase hex"),
        ("candidate_digest", "a" * 64, "64 lowercase hex"),
        ("candidate_commit", "0123456", "40-character"),
        ("candidate_commit", "main", "40-character"),
    ],
)
def test_malformed_inputs_are_named(key, value, message):
    found = ni.problems(**{**GOOD, key: value})
    assert len(found) == 1
    assert message in found[0]


def test_cli_reports_every_problem(capsys):
    code = ni.main(["--night", "x", "--candidate-tag", "y", "--candidate-digest", "z", "--candidate-commit", "w"])
    assert code == ni.EXIT_INVALID
    assert capsys.readouterr().out.count("::error::") == 4
