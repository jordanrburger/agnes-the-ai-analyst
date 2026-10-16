from __future__ import annotations

import inspect
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

ENV_VAR = "AGNES_FEATURE_TRACE"
PER_TEST_ENV_VAR = "AGNES_FEATURE_TRACE_TESTS"
PRODUCT_ROOTS = frozenset({"app", "cli", "connectors", "src", "services"})
TOOL_IDS = (3, 4)
TOOL_NAME = "agnes-feature-trace"
WORKER_KEY = "agnes_feature_trace"
WORKER_ERRORS_KEY = "agnes_feature_trace_errors"
WORKER_TESTS_KEY = "agnes_feature_trace_tests"
SITE_PACKAGES = f"{os.sep}site-packages{os.sep}"


def product_path(filename: str, root: str) -> str | None:
    if filename.startswith(root):
        rel = filename[len(root) :]
    else:
        _, found, rel = filename.rpartition(SITE_PACKAGES)
        if not found:
            return None
    parts = rel.split(os.sep)
    if len(parts) < 2 or parts[0] not in PRODUCT_ROOTS or "tests" in parts[:-1] or not rel.endswith(".py"):
        return None
    return "/".join(parts)


def report(message: str) -> None:
    prefix = "::warning title=Feature trace failed::" if os.environ.get("GITHUB_ACTIONS") == "true" else ""
    sys.stderr.write(
        f"{prefix}{TOOL_NAME}: {message}. Test results are unaffected; this shard writes no trace,"
        " so the feature-coverage job reports it missing.\n"
    )
    sys.stderr.flush()


class FeatureTrace:
    def __init__(self, root: Path, output: Path, per_test_output: Path | None = None) -> None:
        self.root = str(root) + os.sep
        self.output = output
        self.per_test_output = per_test_output
        self.per_test: dict[str, set[str]] = {}
        self.current_files: set[str] | None = None
        self.functions: set[str] = set()
        self.errors: dict[str, str] = {}
        self.tool: int | None = None

    def fail(self, stage: str, error: BaseException | str) -> None:
        detail = error if isinstance(error, str) else f"{type(error).__name__}: {error}"
        self.errors.setdefault(stage, detail)

    def on_start(self, code: Any, offset: int) -> Any:
        try:
            if code.co_flags & inspect.CO_OPTIMIZED:
                rel = product_path(code.co_filename, self.root)
                if rel is not None:
                    self.functions.add(f"{rel}::{code.co_qualname}")
                    if self.current_files is not None:
                        self.current_files.add(rel)
        except Exception as exc:  # noqa: BLE001
            self.fail("recording a call", exc)
        return sys.monitoring.DISABLE

    def start(self) -> None:
        monitoring = sys.monitoring
        free = [tool for tool in TOOL_IDS if monitoring.get_tool(tool) is None]
        if not free:
            taken = ", ".join(f"{tool}={monitoring.get_tool(tool)!r}" for tool in TOOL_IDS)
            self.fail("starting", f"sys.monitoring tool ids are all taken ({taken})")
            return
        tool = free[0]
        monitoring.use_tool_id(tool, TOOL_NAME)
        self.tool = tool
        monitoring.register_callback(tool, monitoring.events.PY_START, self.on_start)
        monitoring.set_events(tool, monitoring.events.PY_START)

    def stop(self) -> None:
        if self.tool is None:
            return
        tool, self.tool = self.tool, None
        monitoring = sys.monitoring
        monitoring.set_events(tool, monitoring.events.NO_EVENTS)
        monitoring.register_callback(tool, monitoring.events.PY_START, None)
        monitoring.free_tool_id(tool)

    @pytest.hookimpl(tryfirst=True)
    def pytest_collection_finish(self, session: pytest.Session) -> None:
        if self.tool is not None or self.errors:
            return
        try:
            self.start()
        except Exception as exc:  # noqa: BLE001
            self.fail("starting", exc)
            try:
                self.stop()
            except Exception as cleanup:  # noqa: BLE001
                self.fail("stopping after a failed start", cleanup)

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_protocol(self, item: pytest.Item) -> Any:
        recording = self.per_test_output is not None and self.tool is not None
        if recording:
            self.current_files = set()
            sys.monitoring.restart_events()
        try:
            yield
        finally:
            if recording and self.current_files is not None:
                self.per_test[item.nodeid] = self.current_files
            self.current_files = None

    @pytest.hookimpl(optionalhook=True)
    def pytest_testnodedown(self, node: Any, error: Any) -> None:
        worker = getattr(getattr(node, "gateway", None), "id", "a worker")
        try:
            output = getattr(node, "workeroutput", None)
            if output is None or WORKER_KEY not in output:
                self.fail(f"collecting {worker}", f"{worker} sent no trace{f' ({error})' if error else ''}")
                return
            self.functions.update(output[WORKER_KEY])
            for test, files in output.get(WORKER_TESTS_KEY, {}).items():
                self.per_test.setdefault(test, set()).update(files)
            for stage, detail in output.get(WORKER_ERRORS_KEY, {}).items():
                self.fail(f"{stage} on {worker}", detail)
        except Exception as exc:  # noqa: BLE001
            self.fail(f"collecting {worker}", exc)

    @pytest.hookimpl(trylast=True)
    def pytest_sessionfinish(self, session: pytest.Session) -> None:
        try:
            self.stop()
        except Exception as exc:  # noqa: BLE001
            self.fail("stopping", exc)
        workeroutput = getattr(session.config, "workeroutput", None)
        if workeroutput is not None:
            workeroutput[WORKER_KEY] = sorted(self.functions)
            workeroutput[WORKER_ERRORS_KEY] = dict(self.errors)
            workeroutput[WORKER_TESTS_KEY] = {test: sorted(files) for test, files in self.per_test.items()}
            return
        if not self.errors:
            try:
                self.output.parent.mkdir(parents=True, exist_ok=True)
                payload = {"functions": sorted(self.functions), "count": len(self.functions)}
                self.output.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")
                if self.per_test_output is not None:
                    self.per_test_output.parent.mkdir(parents=True, exist_ok=True)
                    tests = {test: sorted(files) for test, files in sorted(self.per_test.items())}
                    self.per_test_output.write_text(
                        json.dumps({"tests": tests, "count": len(tests)}, separators=(",", ":")) + "\n",
                        encoding="utf-8",
                    )
                return
            except Exception as exc:  # noqa: BLE001
                self.fail(f"writing {self.output}", exc)
        try:
            self.output.unlink(missing_ok=True)
            if self.per_test_output is not None:
                self.per_test_output.unlink(missing_ok=True)
        except OSError as exc:
            self.fail(f"removing the partial trace {self.output}", exc)
        for stage, detail in self.errors.items():
            report(f"{stage} failed: {detail}")


def pytest_configure(config: pytest.Config) -> None:
    output = os.environ.get(ENV_VAR, "")
    if not output:
        return
    if not hasattr(sys, "monitoring"):
        report(f"{ENV_VAR} needs Python 3.12+ for sys.monitoring, this is {sys.version.split()[0]}")
        return
    per_test = os.environ.get(PER_TEST_ENV_VAR, "")
    config.pluginmanager.register(
        FeatureTrace(config.rootpath, Path(output), Path(per_test) if per_test else None), "agnes-feature-trace"
    )
