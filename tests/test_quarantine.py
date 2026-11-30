from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from scripts.ci import quarantine, quarantine_update

pytest_plugins = ["pytester"]

REPO = Path(__file__).resolve().parents[1]
MAX_QUARANTINE_DAYS = 30
CODEOWNED_PATHS = (
    ".github/workflows/",
    "scripts/ci/",
    "conftest.py",
    "tests/conftest.py",
    "tests/quarantine.",
)


def _today() -> date:
    return datetime.now(UTC).date()


def test_quarantine_entries_are_bounded_and_name_real_tests():
    data = json.loads(quarantine.QUARANTINE_PATH.read_text(encoding="utf-8"))
    assert data["default_owner"]
    problems = []
    for entry in quarantine.load():
        label = entry.test
        if entry.expires > entry.added + timedelta(days=MAX_QUARANTINE_DAYS):
            problems.append(f"{label}: quarantined for more than {MAX_QUARANTINE_DAYS} days")
        if not entry.issue or not entry.reason:
            problems.append(f"{label}: needs a reason and a linked issue")
        path = REPO / quarantine.source_file(entry.test)
        if not path.is_file():
            problems.append(f"{label}: file no longer exists")
            continue
        name = quarantine.function_name(entry.test)
        source = path.read_text(encoding="utf-8")
        if name and f"def {name}(" not in source and f"class {name}" not in source:
            problems.append(f"{label}: test no longer exists")
    assert not problems, "\n".join(problems)


def test_ci_owner_owns_the_ci_paths():
    owner = json.loads(quarantine.QUARANTINE_PATH.read_text(encoding="utf-8"))["default_owner"]
    lines = (REPO / ".github" / "CODEOWNERS").read_text(encoding="utf-8").splitlines()
    for path in CODEOWNED_PATHS:
        assert any(path in line and f"@{owner}" in line for line in lines), f"CODEOWNERS: {path} lacks @{owner}"


def _project(pytester: pytest.Pytester, expires: date) -> None:
    entries = {
        "default_owner": "someone",
        "entries": [
            {
                "test": "test_flaky.py::test_fails",
                "reason": "flaky",
                "added": "2026-01-01",
                "expires": expires.isoformat(),
                "issue": "#1",
            }
        ],
    }
    pytester.makefile(".json", quarantine=json.dumps(entries))
    pytester.makeconftest(
        "from pathlib import Path\n"
        "from scripts.ci import quarantine\n"
        "def pytest_configure(config):\n"
        "    entries = quarantine.load(Path(__file__).parent / 'quarantine.json')\n"
        "    config.pluginmanager.register(quarantine.QuarantinePlugin(entries), 'q')\n"
    )
    pytester.makepyfile(
        test_flaky="def test_fails():\n    assert False\n\ndef test_other_fails():\n    assert False\n\ndef test_passes():\n    pass\n"
    )


def test_quarantined_failure_does_not_fail_but_others_do(pytester: pytest.Pytester):
    _project(pytester, _today() + timedelta(days=5))
    result = pytester.runpytest_inprocess("-p", "no:cacheprovider", "-rx")
    result.assert_outcomes(passed=1, failed=1, xfailed=1)
    result.stdout.fnmatch_lines(["*quarantined tests*", "*test_fails: failed, not gating*"])


def test_a_quarantined_setup_error_still_fails(pytester: pytest.Pytester):
    _project(pytester, _today() + timedelta(days=5))
    pytester.makepyfile(
        test_flaky="import pytest\n\n@pytest.fixture\ndef broken():\n    raise RuntimeError('setup')\n\ndef test_fails(broken):\n    pass\n"
    )
    result = pytester.runpytest_inprocess("-p", "no:cacheprovider")
    result.assert_outcomes(errors=1)


def test_expired_entry_stops_quarantining(pytester: pytest.Pytester):
    _project(pytester, _today() - timedelta(days=1))
    result = pytester.runpytest_inprocess("-p", "no:cacheprovider")
    result.assert_outcomes(passed=1, failed=2)


def test_only_a_test_that_passed_on_its_rerun_in_two_runs_is_proposed_for_quarantine():
    def item(test: str, kinds: list[tuple[str, str]]) -> dict:
        evidence = [{"kind": kind, "run_id": run, "head_sha": "s", "event": "merge_group"} for kind, run in kinds]
        return {"test_id": test, "score": 0.1, "runs": 40, "evidence": evidence}

    def entry(test: str) -> dict:
        return {"test": test, "reason": "r", "added": "2026-11-29", "expires": "2026-12-13", "issue": ""}

    tests = {
        "proven": "tests/test_a.py::test_proven",
        "weak": "tests/test_a.py::test_weak",
        "listed": "tests/test_b.py::test_listed",
        "vitest": "web/src/a.test.tsx::renders",
    }
    report = {
        "top": [
            item(tests["proven"], [("rerun_pass", "1"), ("rerun_pass", "2")]),
            item(
                tests["weak"], [("rerun_pass", "1"), ("same_commit_mixed", "2"), ("unrelated_failure_then_pass", "3")]
            ),
            item(tests["listed"], [("rerun_pass", "1"), ("rerun_pass", "2")]),
            item(tests["vitest"], [("rerun_pass", "1"), ("rerun_pass", "2")]),
        ],
        "suggested_quarantine": [entry(test) for test in tests.values()],
    }
    proven = quarantine_update.proven_flaky(report, ["tests/test_b.py"], 2)
    assert [item.test for item in proven] == [tests["proven"]]
    assert proven[0].run_ids == ["1", "2"]

    data = {"default_owner": "someone", "entries": [entry(tests["listed"])]}
    merged = quarantine_update.add_entries(data, [entry(tests["listed"]), entry(tests["proven"])])
    assert [e["test"] for e in merged["entries"]] == [tests["listed"], tests["proven"]]
    assert quarantine_update.ticket_identifier("https://linear.app/o/issue/TEAG-812/flaky-test") == "TEAG-812"
    assert quarantine_update.ticket_identifier("TEAG-7") == "TEAG-7"
    assert quarantine_update.ticket_identifier("#7") is None
