from __future__ import annotations

import os
import sys
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from scripts.ci.markdown_reads_site.markdown_read_hook import DIR_VAR, ROOT_VAR, TEST_VAR, Recorder

SITE_DIR = Path(__file__).resolve().with_name("markdown_reads_site")
_STATE: dict[str, Recorder] = {}


def pytest_configure(config: pytest.Config) -> None:
    out = os.environ.get(DIR_VAR)
    if not out:
        raise pytest.UsageError(f"{DIR_VAR} must name the directory the markdown reads are written to")
    root = config.rootpath.resolve()
    os.environ[ROOT_VAR] = str(root)
    os.environ.pop(TEST_VAR, None)
    os.environ["PYTHONPATH"] = os.pathsep.join(
        entry for entry in (str(SITE_DIR), os.environ.get("PYTHONPATH", "")) if entry
    )
    recorder = Recorder(root, Path(out), os.environ.get("PYTEST_XDIST_WORKER", "controller"))
    _STATE["recorder"] = recorder
    sys.addaudithook(recorder.hook)


def pytest_unconfigure(config: pytest.Config) -> None:
    recorder = _STATE.pop("recorder", None)
    if recorder is not None:
        recorder.write()


@contextmanager
def _attributed(path: Path) -> Iterator[None]:
    recorder = _STATE.get("recorder")
    try:
        test = path.resolve().relative_to(Path(recorder.root)).as_posix() if recorder else ""
    except ValueError:
        test = ""
    if recorder is None or not test:
        yield
        return
    recorder.current = test
    os.environ[TEST_VAR] = test
    try:
        yield
    finally:
        recorder.current = ""
        os.environ.pop(TEST_VAR, None)


@pytest.hookimpl(hookwrapper=True)
def pytest_make_collect_report(collector: pytest.Collector) -> Generator[None]:
    if isinstance(collector, pytest.Module):
        with _attributed(collector.path):
            yield
    else:
        yield


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item: pytest.Item, nextitem: pytest.Item | None) -> Generator[None]:
    with _attributed(item.path):
        yield
