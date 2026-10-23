from __future__ import annotations

import pytest

from scripts.ci.suite_cpu_ratchet import (
    BUDGET_SECONDS,
    UNRECORDED_TEST_SECONDS,
    UnreadableBlobError,
    collect_exceptions,
    declared_exceptions,
    evaluate,
    file_cost,
    git,
    recorded_seconds,
    show,
)
from scripts.ci.suite_cpu_ratchet import defined_tests as functions_of

SOURCE = """
import pytest

@pytest.mark.parametrize("value", [1, 2, 3])
def test_widths(value):
    pass

class TestGroup:
    def test_method(self):
        pass

def helper():
    pass
"""


def test_parametrised_and_class_tests_are_counted_by_width():
    assert functions_of(SOURCE) == {"test_widths": 3, "TestGroup::test_method": 1}


def test_a_recorded_case_costs_its_timing_and_every_other_case_the_estimate():
    totals = recorded_seconds({"tests/a.py::test_widths[1]": 0.25, "tests/a.py::test_widths[2]": 0.75})
    cost = file_cost("tests/a.py", SOURCE, totals)
    assert cost == 1.0 + 2 * UNRECORDED_TEST_SECONDS


def test_growth_past_the_budget_counts_unless_the_file_names_an_exception():
    per_file = {"tests/a.py": BUDGET_SECONDS + 1, "tests/b.py": 1.0}
    assert evaluate(per_file, {})[0] == BUDGET_SECONDS + 2
    assert evaluate(per_file, {"tests/a.py": "security"}) == (1.0, BUDGET_SECONDS + 1)


def test_exception_files_are_validated_strictly():
    entry = "tests/suite_cpu_exceptions/{}.json".format
    exceptions, problems = collect_exceptions(
        {
            entry("a"): '{"file": "tests/test_a.py", "exception": "security"}',
            entry("a-again"): '{"file": "tests/test_a.py", "exception": "security"}',
            entry("a-other"): '{"file": "tests/test_a.py", "exception": "bug"}',
            entry("b"): '{"file": "tests/test_b.py", "exception": "because"}',
            entry("c"): '{"file": "tests/test_c.py"}',
            entry("d"): "tests/test_d.py: bug",
            entry("e"): '{"file": "src/db.py", "exception": "bug"}',
            "tests/suite_cpu_exceptions/nested/f.json": '{"file": "tests/test_f.py", "exception": "bug"}',
        }
    )
    assert exceptions == {"tests/test_a.py": "security"}
    assert len(problems) == 6
    assert any("two different exceptions" in problem for problem in problems)


def test_a_stale_branch_keeps_the_legacy_file_but_cannot_add_to_it(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    git("init", "-q")
    (tmp_path / "tests").mkdir()
    legacy = tmp_path / "tests" / "suite_cpu_exceptions.json"
    commit = ("-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", "commit", "-qam")
    legacy.write_text('{"tests/test_a.py": "bug"}')
    git("add", ".")
    git(*commit, "base")
    base = git("rev-parse", "HEAD").strip()
    assert declared_exceptions(base, base) == ({"tests/test_a.py": "bug"}, [])
    (tmp_path / "tests" / "suite_cpu_exceptions").mkdir()
    (tmp_path / "tests" / "suite_cpu_exceptions" / "a.json").write_text(
        '{"file": "tests/test_a.py", "exception": "security"}'
    )
    git("add", ".")
    git(*commit, "conflicting directory entry")
    assert "two different exceptions" in declared_exceptions(base, git("rev-parse", "HEAD").strip())[1][0]
    git("rm", "-q", "-r", "tests/suite_cpu_exceptions")
    git(*commit, "drop the directory entry")
    legacy.write_text('{"tests/test_a.py": "bug", "tests/test_b.py": "bug"}')
    git(*commit, "add to the legacy file")
    exceptions, problems = declared_exceptions(base, git("rev-parse", "HEAD").strip())
    assert exceptions == {}
    assert "was replaced by the tests/suite_cpu_exceptions/ directory" in problems[0]


def test_a_blob_present_in_the_tree_but_unreadable_fails_instead_of_reading_as_a_new_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    git("init", "-q")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_x.py").write_text(SOURCE)
    git("add", ".")
    git("-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", "commit", "-qm", "base")
    head = git("rev-parse", "HEAD").strip()
    assert show(head, "tests/test_x.py") == SOURCE
    assert show(head, "tests/test_absent.py") == ""
    blob = git("rev-parse", f"{head}:tests/test_x.py").strip()
    (tmp_path / ".git" / "objects" / blob[:2] / blob[2:]).unlink()
    with pytest.raises(UnreadableBlobError, match=f"tests/test_x.py exists at {head}"):
        show(head, "tests/test_x.py")
