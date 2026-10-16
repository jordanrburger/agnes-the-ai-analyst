from __future__ import annotations

from pathlib import Path

import pytest

from scripts.ci.base_recheck import plan, report_dir, verdict
from scripts.ci.queue_gate_passed import gate_passed


def _junit(path: Path, cases: dict[str, str | None]) -> Path:
    body = ""
    for name, problem in cases.items():
        classname, _, test = name.rpartition("::")
        inner = f'<failure message="{problem}"/>' if problem else ""
        body += f'<testcase classname="{classname}" name="{test}">{inner}</testcase>'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'<testsuites><testsuite name="pytest">{body}</testsuite></testsuites>', encoding="utf-8")
    return path


@pytest.fixture
def trees(tmp_path: Path) -> tuple[Path, Path, Path]:
    head, base, reports = tmp_path / "head", tmp_path / "base", tmp_path / "reports"
    for root in (head, base):
        (root / "tests").mkdir(parents=True)
        (root / "tests" / "test_orders.py").write_text("")
    (head / "tests" / "test_new.py").write_text("")
    return head, base, reports


def _failed_job(reports: Path, cases: dict[str, str | None], name: str = "test-shard (2)") -> list[dict[str, str]]:
    directory = report_dir(name)
    assert directory
    _junit(reports / directory / "junit.xml", cases)
    return [{"name": name, "conclusion": "failure"}, {"name": "test-pg (1)", "conclusion": "success"}]


def test_failing_tests_are_collected_from_the_failed_shards_reports(trees: tuple[Path, Path, Path]) -> None:
    head, base, reports = trees
    jobs = _failed_job(reports, {"tests.test_orders::test_total": "boom", "tests.test_orders::test_ok": None})
    assert plan(jobs, reports, head, base, cap=10) == (["tests/test_orders.py::test_total"], "")


@pytest.mark.parametrize(
    "case",
    [
        pytest.param("over-the-cap", id="over-the-cap"),
        pytest.param("new-test", id="test-file-missing-on-base"),
        pytest.param("collection-error", id="failure-outside-a-test"),
    ],
)
def test_a_failure_the_recheck_cannot_vouch_for_stays_the_entrys(trees: tuple[Path, Path, Path], case: str) -> None:
    head, base, reports = trees
    cases = {
        "over-the-cap": {f"tests.test_orders::test_{number}": "boom" for number in range(3)},
        "new-test": {"tests.test_new::test_added": "boom"},
        "collection-error": {"::tests/test_orders.py": "boom"},
    }[case]
    ids, why = plan(_failed_job(reports, cases), reports, head, base, cap=2)
    assert ids == [] and why


def test_a_shard_that_timed_out_or_left_no_report_is_the_entrys(trees: tuple[Path, Path, Path]) -> None:
    head, base, reports = trees
    assert plan([{"name": "test-shard (1)", "conclusion": "failure"}], reports, head, base, cap=10)[0] == []
    assert plan([{"name": "test-pg (1)", "conclusion": "cancelled"}], reports, head, base, cap=10)[0] == []


def test_the_entry_is_cleared_only_when_every_failing_test_also_fails_on_base(trees: tuple[Path, Path, Path]) -> None:
    _, base, reports = trees
    ids = ["tests/test_orders.py::test_a", "tests/test_orders.py::test_b"]
    both = _junit(reports / "both.xml", {"tests.test_orders::test_a": "x", "tests.test_orders::test_b": "x"})
    one = _junit(reports / "one.xml", {"tests.test_orders::test_a": "x", "tests.test_orders::test_b": None})
    assert verdict(ids, both, base)[0] is True
    assert verdict(ids, one, base)[0] is False
    assert verdict(ids, reports / "missing.xml", base)[0] is False


def test_the_queue_gate_is_the_required_test_job() -> None:
    assert gate_passed([("test-shard (1)", "success"), ("test", "success")])
    assert not gate_passed([("test-shard (1)", "success"), ("test", "failure")])
