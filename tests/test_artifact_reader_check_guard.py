from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).parents[1]

STORED_RESULT_READS = {
    "snapshot",
    "manifest_for",
    "_current_rows",
    "verification_detail",
    "action_result",
    "numbers_item",
    "owned_query_name",
    "read_query",
}
ALLOWED = {
    "app/api/artifacts.py",
    "app/api/artifacts_reader.py",
    "app/api/home_pins.py",
    "app/artifacts/knowledge.py",
    "app/chat/artifact_selection_rich.py",
    "src/artifacts/action_inputs.py",
    "src/artifacts/agent_access.py",
    "src/artifacts/certification_prefill.py",
    "src/artifacts/filtered_runs.py",
    "src/artifacts/live_data.py",
    "src/artifacts/reader_data_status.py",
    "src/monitoring/authority.py",
    "src/monitoring/sources.py",
}
MAY_COMPUTE = {"src/artifacts/audience.py", "src/artifacts/filtered_runs.py", "src/artifacts/live_data.py"}
MAY_SERVE_ANYONE = {"app/artifacts/reader_auth.py", "src/artifacts/audience.py"}


def _trees():
    for top in ("app", "src", "services"):
        for path in (ROOT / top).rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            if "live_data" in text or "audience" in text or "filtered_runs" in text or "read_query" in text:
                yield path.relative_to(ROOT).as_posix(), ast.parse(text)


def test_only_reviewed_modules_read_stored_live_data_or_skip_the_reader():
    reads, compute, anyone = set(), set(), set()
    for name, tree in _trees():
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                called = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
                if called in STORED_RESULT_READS and (called != "snapshot" or len(node.args) >= 2):
                    reads.add(name)
            if isinstance(node, (ast.Name, ast.Attribute)):
                word = node.id if isinstance(node, ast.Name) else node.attr
                if word == "COMPUTE":
                    compute.add(name)
                if word == "ANYONE":
                    anyone.add(name)
    unreviewed = reads - ALLOWED
    assert unreviewed == set(), (
        "these modules read an artifact's stored live data: check their own reader with "
        "src.artifacts.audience.require_audience(artifact, reader=...) before adding them here"
    )
    assert compute <= MAY_COMPUTE and anyone <= MAY_SERVE_ANYONE
