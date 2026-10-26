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


ni = _load("rc_candidate_inputs_under_test", "scripts/rc/candidate_inputs.py")

GOOD = {
    "candidate_tag": "v2026.42.0",
    "candidate_digest": "sha256:" + "a" * 64,
    "candidate_commit": "0123456789abcdef0123456789abcdef01234567",
}


@pytest.mark.parametrize("tag", ["v2026.42.0", "v2026.53.12", "v2027.1.0", "stable-2026.10.3", "stable-2026.10.7054"])
def test_a_version_tag_or_a_dated_build_tag_is_a_candidate(tag):
    assert ni.problems(**{**GOOD, "candidate_tag": tag}) == []


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("candidate_tag", "stable-2026.10", "build tag"),
        ("candidate_tag", "Stable-2026.10.3", "build tag"),
        ("candidate_tag", "v2026.42", "build tag"),
        ("candidate_tag", "v2026.042.0", "build tag"),
        ("candidate_tag", "v2026.54.0", "build tag"),
        ("candidate_tag", "v2026.42.01", "build tag"),
        ("candidate_tag", "v1.6.0", "build tag"),
        ("candidate_tag", "v2026.42.0\n", "build tag"),
        ("candidate_tag", "v2026.42.0; rm -rf /", "build tag"),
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
    code = ni.main(["--candidate-tag", "y", "--candidate-digest", "z", "--candidate-commit", "w"])
    assert code == ni.EXIT_INVALID
    assert capsys.readouterr().out.count("::error::") == 3
