from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from tests.remote.conftest import REMOTE_DIR, TRACKER_ID, load_known_issues

pytest_plugins = ["pytester"]

REPO_ROOT = REMOTE_DIR.parents[1]
LIVE_PARAMETRIZED = {"test_route_sweep.py::test_get_route"}
REMOTE_ENV = ("AGNES_RC_URL", "AGNES_RC_TOKEN")
REFUSED_ENTRIES = {
    "no issue": "note: n\n",
    "a bare finding code": "issue: C6-004\nnote: n\n",
    "a bare GitHub number": "issue: '#3222'\nnote: n\n",
    "the retired finding key": "finding: C6-004\nissue: TEAG-1\nnote: n\n",
    "no note": "issue: TEAG-1\n",
    "a broken match": "issue: TEAG-1\nnote: n\nmatch: '('\n",
}
HOOKED_CONFTEST = """
from pathlib import Path

from tests.remote import conftest as remote

KNOWN = remote.load_known_issues(Path(__file__).with_name("known_issues.yaml"))
pytest_runtest_makereport = remote.pytest_runtest_makereport


def pytest_collection_modifyitems(items):
    for item in items:
        if item.name in KNOWN:
            remote.mark_known_issue(item, KNOWN[item.name])
"""
HOOKED_KNOWN = """
test_known_failure: {issue: TEAG-1, note: n, match: 'the known defect'}
test_other_failure: {issue: TEAG-1, note: n, match: 'the known defect'}
test_setup_failure: {issue: TEAG-1, note: n, match: 'the known defect'}
test_now_passing: {issue: TEAG-1, note: n, match: 'the known defect'}
test_any_failure: {issue: owner/repo#2, note: n}
"""
HOOKED_TESTS = """
import pytest


@pytest.fixture
def broken():
    raise RuntimeError("seeding failed")


def test_known_failure():
    assert False, "the known defect"


def test_other_failure():
    assert False, "a different defect"


def test_setup_failure(broken):
    pass


def test_now_passing():
    pass


def test_any_failure():
    raise ValueError("whatever")
"""


def _summarize_junit():
    spec = importlib.util.spec_from_file_location("rc_known_summarize", REPO_ROOT / "scripts/rc/summarize_junit.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["rc_known_summarize"] = module
    spec.loader.exec_module(module)
    return module


def _collected_node_ids() -> set[str]:
    env = {k: v for k, v in os.environ.items() if k not in REMOTE_ENV}
    completed = subprocess.run(
        [sys.executable, "-m", "pytest", str(REMOTE_DIR), "--collect-only", "-q", "-m", "remote or not remote"]
        + ["-p", "no:cacheprovider"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=50,
        check=False,
    )
    assert completed.returncode == 0, (
        f"collecting tests/remote failed:\n{completed.stdout[-2000:]}{completed.stderr[-2000:]}"
    )
    prefix = f"{REMOTE_DIR.relative_to(REPO_ROOT).as_posix()}/"
    return {line.removeprefix(prefix) for line in completed.stdout.splitlines() if "::" in line}


def test_every_known_issue_names_a_collected_test() -> None:
    collected = _collected_node_ids()
    functions = {node_id.partition("[")[0] for node_id in collected}
    stale = sorted(
        node_id
        for node_id in load_known_issues()
        if node_id not in collected
        and not (node_id.partition("[")[0] in LIVE_PARAMETRIZED and node_id.partition("[")[0] in functions)
    )
    assert not stale, f"known_issues.yaml entries that match no test in tests/remote (renamed or removed?): {stale}"


def test_every_known_issue_names_a_tracker_and_says_what_fails(tmp_path: Path) -> None:
    known = load_known_issues()
    assert known and all(TRACKER_ID.match(entry.issue) and entry.note.strip() for entry in known.values())
    for what, entry in REFUSED_ENTRIES.items():
        path = tmp_path / "known_issues.yaml"
        path.write_text("test_x.py::test_y:\n" + textwrap.indent(entry, "  "))
        with pytest.raises(pytest.UsageError):
            load_known_issues(path)
            pytest.fail(f"an entry with {what} was accepted")


def test_a_known_issue_covers_only_the_failure_it_matches(pytester: pytest.Pytester) -> None:
    pytester.makeconftest(HOOKED_CONFTEST)
    pytester.makefile(".yaml", known_issues=HOOKED_KNOWN)
    pytester.makepyfile(test_hooked=HOOKED_TESTS)
    junit = pytester.path / "junit.xml"
    pytester.runpytest_inprocess("-p", "no:cacheprovider", f"--junitxml={junit}")
    summ = _summarize_junit()
    cases = summ.parse_junit(junit)
    assert {case.node_id: case.outcome for case in cases} == {
        "test_hooked.py::test_known_failure": "xfailed",
        "test_hooked.py::test_other_failure": "failed",
        "test_hooked.py::test_setup_failure": "failed",
        "test_hooked.py::test_now_passing": "passed",
        "test_hooked.py::test_any_failure": "xfailed",
    }
    known = {
        f"test_hooked.py::{name}": entry for name, entry in summ.load_known(pytester.path / "known_issues.yaml").items()
    }
    summary = summ.summarize(cases, known)
    assert sorted(case.node_id for case in summary.new_failures) == [
        "test_hooked.py::test_other_failure",
        "test_hooked.py::test_setup_failure",
    ]
    assert sorted((case.node_id, label) for case, label in summary.known_failing) == [
        ("test_hooked.py::test_any_failure", "known: owner/repo#2 | ValueError: whatever"),
        ("test_hooked.py::test_known_failure", "known: TEAG-1 | AssertionError: the known defect"),
    ]
    assert [(case.node_id, entry.label) for case, entry in summary.known_passing] == [
        ("test_hooked.py::test_now_passing", "TEAG-1")
    ]
