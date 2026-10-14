from __future__ import annotations

from pathlib import Path

import pytest

_reruns: list[str] = []


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--rerun-report",
        action="store",
        default=None,
        help="Write the node id of every test pytest-rerunfailures reran to this file, one per line.",
    )


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    if report.outcome == "rerun":
        _reruns.append(f"{report.nodeid}\t{report.when}")


def pytest_sessionfinish(session: pytest.Session) -> None:
    path = session.config.getoption("--rerun-report")
    if path is None or hasattr(session.config, "workerinput"):
        return
    Path(path).write_text("".join(f"{line}\n" for line in _reruns), encoding="utf-8")
