from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

QUARANTINE_PATH = Path(__file__).resolve().parents[2] / "tests" / "quarantine.json"
GATING_EVENTS = frozenset({"pull_request", "merge_group"})
WASXFAIL_PREFIX = "quarantined"
DEFAULT_DAYS = 14
VITEST_SEPARATOR = " > "


@dataclass(frozen=True)
class Entry:
    test: str
    reason: str
    owner: str
    added: date
    expires: date
    issue: str

    def matches(self, nodeid: str) -> bool:
        return nodeid == self.test or nodeid.startswith(
            (self.test + "::", self.test + "[", self.test + VITEST_SEPARATOR)
        )

    def expired(self, today: date) -> bool:
        return today > self.expires


def load(path: Path = QUARANTINE_PATH) -> list[Entry]:
    data = json.loads(path.read_text(encoding="utf-8"))
    owner = data["default_owner"]
    return [_entry(raw, owner) for raw in data["entries"]]


def _entry(raw: dict[str, str], owner: str) -> Entry:
    added = date.fromisoformat(raw["added"])
    expires = date.fromisoformat(raw["expires"]) if "expires" in raw else added + timedelta(days=DEFAULT_DAYS)
    return Entry(
        test=raw["test"],
        reason=raw["reason"],
        owner=raw.get("owner", owner),
        added=added,
        expires=expires,
        issue=raw["issue"],
    )


def gating_run() -> bool:
    return os.environ.get("GITHUB_EVENT_NAME") in GATING_EVENTS


def source_file(test: str) -> str:
    return test.split("::", 1)[0].split(VITEST_SEPARATOR, 1)[0]


def function_name(test: str) -> str | None:
    if VITEST_SEPARATOR in test:
        return None
    parts = test.split("::")
    if len(parts) < 2:
        return None
    return re.sub(r"\[.*$", "", parts[-1])


class QuarantinePlugin:
    def __init__(self, entries: list[Entry], today: date | None = None) -> None:
        today = today or datetime.now(UTC).date()
        self.active = [entry for entry in entries if not entry.expired(today)]
        self.outcomes: dict[str, tuple[Entry, str]] = {}

    def _entry_for(self, nodeid: str) -> Entry | None:
        for entry in self.active:
            if entry.matches(nodeid):
                return entry
        return None

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_makereport(self, item: pytest.Item, call: pytest.CallInfo):  # type: ignore[no-untyped-def]
        outcome = yield
        report = outcome.get_result()
        entry = self._entry_for(item.nodeid)
        if entry is None or report.when != "call" or report.outcome != "failed":
            return
        report.outcome = "skipped"
        report.wasxfail = (
            f"{WASXFAIL_PREFIX} until {entry.expires} ({entry.issue}, owner {entry.owner}): {entry.reason}"
        )

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        entry = self._entry_for(report.nodeid)
        if entry is None:
            return
        if getattr(report, "wasxfail", "").startswith(WASXFAIL_PREFIX):
            self.outcomes[report.nodeid] = (entry, "failed, not gating")
        elif report.failed:
            self.outcomes[report.nodeid] = (entry, f"{report.when} failed, gating")
        elif report.skipped:
            self.outcomes[report.nodeid] = (entry, "skipped")
        elif report.when == "call" and report.passed and report.nodeid not in self.outcomes:
            self.outcomes[report.nodeid] = (entry, "passed")

    def summary_lines(self) -> list[str]:
        return [
            f"{nodeid}: {outcome} (quarantined until {entry.expires}, {entry.issue}, owner @{entry.owner})"
            for nodeid, (entry, outcome) in sorted(self.outcomes.items())
        ]

    def pytest_terminal_summary(self, terminalreporter) -> None:  # type: ignore[no-untyped-def]
        lines = self.summary_lines()
        if not lines:
            return
        terminalreporter.section("quarantined tests")
        for line in lines:
            terminalreporter.write_line(line)
        target = os.environ.get("GITHUB_STEP_SUMMARY")
        if target:
            with open(target, "a", encoding="utf-8") as handle:
                handle.write("### Quarantined tests\n\n")
                handle.write("".join(f"- {line}\n" for line in lines))
                handle.write("\n")
