from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.ci.queue_durations import NO_FULL_RUN, main

FILES = ("tests/test_a.py", "tests/test_b.py", "tests/db_pg/test_p.py")


def _case(classname: str, name: str, seconds: float, outcome: str = "") -> str:
    child = f"<{outcome}/>" if outcome else ""
    return f'<testcase classname="{classname}" name="{name}" time="{seconds}">{child}</testcase>'


def _report(runs: Path, run: str, shard: str, cases: list[str]) -> None:
    target = runs / run / shard
    target.mkdir(parents=True)
    (target / "junit.xml").write_text(f"<testsuites><testsuite>{''.join(cases)}</testsuite></testsuites>")


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    for path in FILES:
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text("")
    return tmp_path


def _build(tree: Path, *extra: str) -> tuple[int, dict[str, float] | None]:
    out = tree / "weights.json"
    code = main(
        ["build", "--runs", str(tree / "runs"), "--tree", str(tree), "--previous", str(tree / "previous.json")]
        + ["--out", str(out), *extra]
    )
    return code, json.loads(out.read_text()) if out.exists() else None


def test_weights_are_the_median_over_full_runs_of_the_tests_the_newest_run_collected(tree):
    runs = tree / "runs"
    (tree / "previous.json").write_text(
        json.dumps({"tests/test_a.py::test_skipped": 4.0, "tests/test_a.py::test_gone": 9.0})
    )
    for run, a_time, extra, p_cases in (
        ("101", 1.0, "test_gone", [_case("tests.db_pg.test_p", "test_p", 3.0)]),
        ("102", 5.0, "test_gone", [_case("tests.db_pg.test_p", "test_p", 7.0)]),
        ("103", 2.0, "test_new", [_case("tests.db_pg.test_p", "test_p", t) for t in (60.0, 4.0)]),
    ):
        _report(
            runs,
            run,
            "ci-results-test-shard-1",
            [
                _case("tests.test_a", "test_one[x]", a_time),
                _case("tests.test_a.TestGroup", "test_in_class", 0.5),
                _case("tests.test_a", "test_skipped", 0.0, "skipped"),
                _case("tests.test_a", "test_failed", 60.0, "failure"),
                _case("tests.test_a", extra, 3.0),
                _case("tests.test_b", "test_b", 1.0),
            ],
        )
        _report(runs, run, "ci-results-test-pg-1", p_cases)
    _report(runs, "104", "ci-results-test-shard-1", [_case("tests.test_a", "test_one[x]", 100.0)])
    _report(runs, "105", "ci-results-test-pg-1", [_case("tests.db_pg.test_p", "test_p", 100.0)])
    _report(runs, "105", "ci-results-test-shard-1", [_case("tests.test_a", "test_one[x]", 100.0)])

    code, weights = _build(tree, "--reports", "2")

    assert code == 0
    assert weights == {
        "tests/db_pg/test_p.py::test_p": 5.0,
        "tests/test_a.py::TestGroup::test_in_class": 0.5,
        "tests/test_a.py::test_new": 3.0,
        "tests/test_a.py::test_one[x]": 2.0,
        "tests/test_a.py::test_skipped": 4.0,
        "tests/test_b.py::test_b": 1.0,
    }


def test_without_a_full_run_nothing_is_written(tree):
    _report(tree / "runs", "101", "ci-results-test-shard-1", [_case("tests.test_a", "test_one", 1.0)])
    code, weights = _build(tree)
    assert code == NO_FULL_RUN
    assert weights is None


@pytest.mark.parametrize(
    ("content", "accepted"),
    [
        ('{"tests/test_a.py::test_one": 1.5}', True),
        ("{}", False),
        ("[1, 2]", False),
        ("{not json", False),
        ('{"tests/test_a.py": 1.5}', False),
        ('{"tests/test_a.py::test_one": "1.5"}', False),
        ('{"tests/test_a.py::test_one": -1}', False),
        ('{"tests/test_a.py::test_one": NaN}', False),
    ],
)
def test_check_accepts_only_a_mapping_of_test_ids_to_finite_seconds(tmp_path, content, accepted):
    weights = tmp_path / "weights.json"
    weights.write_text(content)
    assert main(["check", str(weights)]) == (0 if accepted else 1)
