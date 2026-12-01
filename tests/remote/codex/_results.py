from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

RESULTS_ENV = "AGNES_RC_CODEX_RESULTS"
PLUGIN_NAME = "codex-results"


def results_path() -> Path:
    default = Path(__file__).resolve().parent / ".results" / "results.json"
    return Path(os.environ.get(RESULTS_ENV) or default)


def _marker_arg(item: pytest.Item, name: str):
    marker = item.get_closest_marker(name)
    return marker.args[0] if marker and marker.args else None


def _state(report: pytest.TestReport) -> str:
    if hasattr(report, "wasxfail"):
        return "known_issue"
    if report.skipped:
        return "skipped"
    return report.outcome


def _reason(report: pytest.TestReport) -> str | None:
    if hasattr(report, "wasxfail"):
        return str(report.wasxfail)
    if report.skipped and isinstance(report.longrepr, tuple):
        return str(report.longrepr[2])
    if report.failed:
        return str(report.longrepr)[-1500:]
    return None


class ResultsPlugin:
    def __init__(self, meta: dict):
        self.meta = meta
        self.rows: dict[str, dict] = {}
        self.evidence: dict[str, dict] = {}
        self.selected = 0

    def pytest_collection_finish(self, session):
        self.selected = sum(1 for item in session.items if item.get_closest_marker("codex"))

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_makereport(self, item: pytest.Item, call):
        outcome = yield
        report = outcome.get_result()
        if not item.get_closest_marker("codex"):
            return
        if report.when == "teardown":
            row = self.rows.get(item.nodeid)
            if row is not None and report.failed and row["state"] != "failed":
                row["state"] = "failed"
                row["reason"] = f"teardown failed: {_reason(report)}"
            return
        final = report.when == "call" or (report.when == "setup" and (report.skipped or report.failed))
        if not final:
            return
        self.rows[item.nodeid] = {
            "id": item.nodeid,
            "scenario": _marker_arg(item, "scenario"),
            "area": _marker_arg(item, "codex_area"),
            "matrix_row": _marker_arg(item, "matrix_row"),
            "client": "codex-cli",
            "state": _state(report),
            "reason": _reason(report),
            "duration_s": round(report.duration, 2),
            "evidence": self.evidence.get(item.nodeid, {}),
        }

    def pytest_sessionfinish(self, session):
        if session.config.option.collectonly or (not self.rows and not self.selected):
            return
        path = results_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        previous = json.loads(path.read_text()) if path.exists() else {}
        manual = [r for r in previous.get("results", []) if str(r.get("id", "")).startswith("manual::")]
        rows = list(self.rows.values())
        payload = {"meta": {**self.meta, "finished": time.time()}, "results": [*rows, *manual]}
        path.write_text(json.dumps(payload, indent=2, default=str))
