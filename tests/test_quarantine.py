from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from scripts.ci import quarantine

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


def test_quarantine_list_is_current_and_names_real_tests():
    data = json.loads(quarantine.QUARANTINE_PATH.read_text(encoding="utf-8"))
    assert data["default_owner"]
    problems = []
    for entry in quarantine.load():
        label = entry.test
        if entry.expired(_today()):
            problems.append(f"{label}: expired on {entry.expires}; fix the test or remove the entry")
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
