from __future__ import annotations

import inspect
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

ENV_VAR = "AGNES_FEATURE_TRACE"
PRODUCT_ROOTS = frozenset({"app", "cli", "connectors", "src", "services"})
TOOL_IDS = (3, 4)
TOOL_NAME = "agnes-feature-trace"
WORKER_KEY = "agnes_feature_trace"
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


class FeatureTrace:
    def __init__(self, root: Path, output: Path) -> None:
        self.root = str(root) + os.sep
        self.output = output
        self.functions: set[str] = set()
        self.tool: int | None = None

    def on_start(self, code: Any, offset: int) -> Any:
        if code.co_flags & inspect.CO_OPTIMIZED:
            rel = product_path(code.co_filename, self.root)
            if rel is not None:
                self.functions.add(f"{rel}::{code.co_qualname}")
        return sys.monitoring.DISABLE

    def start(self) -> None:
        monitoring = sys.monitoring
        free = [tool for tool in TOOL_IDS if monitoring.get_tool(tool) is None]
        if not free:
            raise pytest.UsageError(f"{ENV_VAR}: sys.monitoring tool ids {TOOL_IDS} are all taken")
        self.tool = free[0]
        monitoring.use_tool_id(self.tool, TOOL_NAME)
        monitoring.register_callback(self.tool, monitoring.events.PY_START, self.on_start)
        monitoring.set_events(self.tool, monitoring.events.PY_START)

    def stop(self) -> None:
        if self.tool is None:
            return
        monitoring = sys.monitoring
        monitoring.set_events(self.tool, monitoring.events.NO_EVENTS)
        monitoring.register_callback(self.tool, monitoring.events.PY_START, None)
        monitoring.free_tool_id(self.tool)
        self.tool = None

    @pytest.hookimpl(tryfirst=True)
    def pytest_collection_finish(self, session: pytest.Session) -> None:
        if self.tool is None:
            self.start()

    @pytest.hookimpl(optionalhook=True)
    def pytest_testnodedown(self, node: Any, error: Any) -> None:
        self.functions.update(getattr(node, "workeroutput", {}).get(WORKER_KEY, []))

    @pytest.hookimpl(trylast=True)
    def pytest_sessionfinish(self, session: pytest.Session) -> None:
        self.stop()
        workeroutput = getattr(session.config, "workeroutput", None)
        if workeroutput is not None:
            workeroutput[WORKER_KEY] = sorted(self.functions)
            return
        self.output.parent.mkdir(parents=True, exist_ok=True)
        payload = {"functions": sorted(self.functions), "count": len(self.functions)}
        self.output.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")


def pytest_configure(config: pytest.Config) -> None:
    output = os.environ.get(ENV_VAR, "")
    if not output:
        return
    if not hasattr(sys, "monitoring"):
        raise pytest.UsageError(f"{ENV_VAR} needs Python 3.12+ for sys.monitoring")
    config.pluginmanager.register(FeatureTrace(config.rootpath, Path(output)), "agnes-feature-trace")
