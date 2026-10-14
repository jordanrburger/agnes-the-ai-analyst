from __future__ import annotations

from pathlib import Path

import pytest

_rerun: set[str] = set()
_passed_after_rerun: list[str] = []


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--rerun-report",
        action="store",
        default=None,
        help="Write the node id of every test that passed only on a pytest-rerunfailures rerun to this file, one per line.",
    )


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    if report.outcome == "rerun":
        _rerun.add(report.nodeid)
    elif report.when == "call" and report.passed and report.nodeid in _rerun:
        _passed_after_rerun.append(report.nodeid)


def pytest_sessionfinish(session: pytest.Session) -> None:
    path = session.config.getoption("--rerun-report")
    if path is None or hasattr(session.config, "workerinput"):
        return
    Path(path).write_text("".join(f"{nodeid}\n" for nodeid in _passed_after_rerun), encoding="utf-8")
