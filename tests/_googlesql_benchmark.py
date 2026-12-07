from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Generator

import pytest

import app.api.query as query_mod
from scripts.benchmarks.googlesql import CASES
from src.googlesql_reading import googlesql_reading_agrees

_RESULT = pytest.StashKey[int | TimeoutError | None]()


def _verify_selected_benchmark(item: pytest.Function) -> int | TimeoutError | None:
    config = item.config
    if (
        config.getoption("--lane", default=None) != "impacted"
        or config.getoption("--shard-files", default=None) is not None
        or config.getoption("setuponly", default=False)
        or os.environ.get("CI")
        or os.environ.get("GITHUB_ACTIONS")
        or sys.platform not in {"darwin", "linux"}
        or query_mod._googlesql_reading_agrees is not googlesql_reading_agrees
        or any("::" in arg for arg in config.args)
    ):
        return None
    selected = {
        case.callspec.params["case"]
        for case in item.session.items
        if case.parent is item.parent and isinstance(case, pytest.Function) and case.originalname == item.originalname
    }
    if selected != set(CASES):
        return None

    from scripts.dev.googlesql_benchmark import BenchmarkTimeout, cache_directory, run

    try:
        return run(config.rootpath, cache_directory())
    except BenchmarkTimeout as error:
        return TimeoutError(str(error))
    except (OSError, SyntaxError, ValueError, subprocess.SubprocessError) as error:
        print(f"Running GoogleSQL cases directly: {error}", file=sys.stderr)
        return None


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_protocol(item: pytest.Item) -> Generator[None, bool | None, bool | None]:
    if isinstance(item, pytest.Function) and "local_googlesql_benchmark" in item.fixturenames:
        if _RESULT not in item.session.stash:
            item.session.stash[_RESULT] = _verify_selected_benchmark(item)
    return (yield)


@pytest.fixture(scope="module")
def local_googlesql_benchmark(request: pytest.FixtureRequest) -> Generator[bool]:
    status = request.session.stash.get(_RESULT, None)
    if isinstance(status, TimeoutError):
        pytest.fail(str(status))
    yield status == 0
    if status:
        pytest.fail(f"The isolated GoogleSQL benchmark exited {status}. Its cases also ran directly.")
