from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

TARGETS_ENV = "MUTATION_PROBE_TARGETS"
OUTPUT_ENV = "MUTATION_PROBE_MAP"


class LineTracer:
    def __init__(self, targets: dict[str, str]) -> None:
        self.targets = {os.path.realpath(path): rel for path, rel in targets.items()}
        self.resolved: dict[str, str | None] = {}
        self.current: str | None = None
        self.hits: dict[str, dict[str, set[int]]] = {}
        self.failed: set[str] = set()
        self.skipped: set[str] = set()
        self.tool = next(
            tool for tool in (sys.monitoring.COVERAGE_ID, 3, 4, 5) if sys.monitoring.get_tool(tool) is None
        )

    def start(self) -> None:
        events = sys.monitoring.events
        sys.monitoring.use_tool_id(self.tool, "mutation_probe")
        sys.monitoring.register_callback(self.tool, events.PY_START, self.on_start)
        sys.monitoring.register_callback(self.tool, events.LINE, self.on_line)
        sys.monitoring.set_events(self.tool, events.PY_START)

    def stop(self) -> None:
        sys.monitoring.set_events(self.tool, 0)
        sys.monitoring.register_callback(self.tool, sys.monitoring.events.PY_START, None)
        sys.monitoring.register_callback(self.tool, sys.monitoring.events.LINE, None)
        sys.monitoring.free_tool_id(self.tool)

    def target_of(self, filename: str) -> str | None:
        if filename not in self.resolved:
            self.resolved[filename] = self.targets.get(os.path.realpath(filename))
        return self.resolved[filename]

    def on_start(self, code, offset):
        if self.target_of(code.co_filename) is not None:
            sys.monitoring.set_local_events(self.tool, code, sys.monitoring.events.LINE)
        return sys.monitoring.DISABLE

    def on_line(self, code, line):
        if self.current is not None:
            rel = self.target_of(code.co_filename)
            if rel is not None:
                self.hits.setdefault(self.current, {}).setdefault(rel, set()).add(line)
        return sys.monitoring.DISABLE

    def enter(self, nodeid: str) -> None:
        self.current = nodeid
        sys.monitoring.restart_events()

    def leave(self) -> None:
        self.current = None

    def report(self) -> dict[str, object]:
        excluded = self.failed | self.skipped
        return {
            "tests": {
                nodeid: {rel: sorted(lines) for rel, lines in files.items()}
                for nodeid, files in sorted(self.hits.items())
                if nodeid not in excluded
            },
            "failed": sorted(self.failed),
            "skipped": sorted(self.skipped - self.failed),
        }


_tracer: LineTracer | None = None


def pytest_configure(config: pytest.Config) -> None:
    global _tracer
    if _tracer is None and os.environ.get(TARGETS_ENV):
        _tracer = LineTracer(json.loads(os.environ[TARGETS_ENV]))
        _tracer.start()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_setup(item: pytest.Item):
    if _tracer is not None:
        _tracer.enter(item.nodeid)
    try:
        return (yield)
    finally:
        if _tracer is not None:
            _tracer.leave()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item: pytest.Item):
    if _tracer is not None:
        _tracer.enter(item.nodeid)
    try:
        return (yield)
    finally:
        if _tracer is not None:
            _tracer.leave()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_teardown(item: pytest.Item, nextitem: pytest.Item | None):
    if _tracer is not None:
        _tracer.enter(item.nodeid)
    try:
        return (yield)
    finally:
        if _tracer is not None:
            _tracer.leave()


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    if _tracer is None:
        return
    if report.failed:
        _tracer.failed.add(report.nodeid)
    elif report.skipped:
        _tracer.skipped.add(report.nodeid)


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    global _tracer
    if _tracer is None:
        return
    _tracer.stop()
    Path(os.environ[OUTPUT_ENV]).write_text(json.dumps(_tracer.report()), encoding="utf-8")
    _tracer = None
