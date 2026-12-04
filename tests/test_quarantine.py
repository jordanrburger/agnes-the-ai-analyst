from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from scripts.ci import flaky_evidence, quarantine, quarantine_update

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


def test_a_test_that_failed_and_passed_on_one_commit_in_two_runs_is_flagged_and_proposed():
    as_of = datetime(2026, 11, 20, 5, 15, tzinfo=UTC)
    window = timedelta(days=14)
    pytest_id = flaky_evidence.test_id("tests/test_quarantine.py::test_ci_owner_owns_the_ci_paths[x]")
    vitest_id = flaky_evidence.test_id("vitest:src/patterns/IndexPage.single.test.tsx > IndexPage — nothing found")
    assert pytest_id == "tests/test_quarantine.py::test_ci_owner_owns_the_ci_paths"
    assert vitest_id == "web/src/patterns/IndexPage.single.test.tsx > IndexPage — nothing found"
    assert flaky_evidence.test_id("vitest-unhandled:src/a.ts") is None

    def event(test: str, kind: str, run: str, days_ago: float) -> flaky_evidence.Event:
        return flaky_evidence.Event(test, kind, run, (as_of - timedelta(days=days_ago)).isoformat())

    events = [
        event(pytest_id, flaky_evidence.RERUN_PASS, "1", 1),
        event(pytest_id, flaky_evidence.ATTEMPT_PASS, "2", 3),
        event(vitest_id, flaky_evidence.ATTEMPT_PASS, "3", 2),
        event(vitest_id, flaky_evidence.ATTEMPT_PASS, "3", 2),
        event(vitest_id, flaky_evidence.ATTEMPT_PASS, "4", 15),
        event("tests/test_quarantine.py::test_gone", flaky_evidence.RERUN_PASS, "5", 1),
        event("tests/test_quarantine.py::test_gone", flaky_evidence.RERUN_PASS, "6", 2),
    ]
    found = flaky_evidence.flagged(events, as_of, window, 2)
    assert sorted(found) == [pytest_id, "tests/test_quarantine.py::test_gone"]
    assert [e.run for e in found[pytest_id]] == ["2", "1"]

    found[vitest_id] = [events[2], events[4]]
    flagged = flaky_evidence.flagged_report(found, "o/r")
    listed = quarantine.Entry(pytest_id, "r", "o", date(2026, 11, 1), date(2026, 11, 15), "TEAG-1")
    today = as_of.date()
    proven = quarantine_update.proven_flaky(flagged, [listed], quarantine_update.test_exists(REPO), today)
    assert [item.test for item in proven] == [vitest_id]
    assert proven[0].expires == "2026-12-04" and len(proven[0].runs) == 2
    assert not quarantine_update.test_exists(REPO)(vitest_id + " > a name no longer in the file")

    data = {"default_owner": "someone", "entries": [{"test": pytest_id}]}
    merged = quarantine_update.add_entries(data, [{"test": pytest_id}, {"test": vitest_id}])
    assert [e["test"] for e in merged["entries"]] == [pytest_id, vitest_id]
    assert quarantine_update.ticket_identifier("https://linear.app/o/issue/TEAG-812/flaky-test") == "TEAG-812"
    assert quarantine_update.ticket_identifier("#7") is None
