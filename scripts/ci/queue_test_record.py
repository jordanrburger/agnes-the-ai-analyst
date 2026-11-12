from __future__ import annotations

from pathlib import Path

import pytest

from scripts.ci.queue_test_files import COLLECTED, DONE

_dir: Path | None = None


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--record-dir",
        action="store",
        default=None,
        help="Record the node ids this run collected and the ones that finished (passed or skipped) here.",
    )


def pytest_configure(config: pytest.Config) -> None:
    global _dir
    path = config.getoption("--record-dir")
    if path is None or hasattr(config, "workerinput"):
        return
    _dir = Path(path)
    _dir.mkdir(parents=True, exist_ok=True)
    (_dir / COLLECTED).write_text("", encoding="utf-8")
    (_dir / DONE).write_text("", encoding="utf-8")


def _append(name: str, lines: list[str]) -> None:
    if _dir is None or not lines:
        return
    with (_dir / name).open("a", encoding="utf-8") as handle:
        handle.write("".join(f"{line}\n" for line in lines))


def pytest_collection_finish(session: pytest.Session) -> None:
    if not hasattr(session.config, "workerinput"):
        _append(COLLECTED, [item.nodeid for item in session.items])


def pytest_xdist_node_collection_finished(node, ids: list[str]) -> None:
    if _dir is not None and not (_dir / COLLECTED).read_text(encoding="utf-8"):
        _append(COLLECTED, list(ids))


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    finished = (report.when == "call" and report.outcome in ("passed", "skipped")) or (
        report.when == "setup" and report.skipped
    )
    if finished:
        _append(DONE, [report.nodeid])
