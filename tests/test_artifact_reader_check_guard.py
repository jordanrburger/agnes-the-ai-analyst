from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).parents[1]

READS = {
    "manifest_for",
    "_current_rows",
    "verification_detail",
    "evidence_detail",
    "action_result",
    "numbers_item",
    "viewer_numbers_item",
    "get_viewer_result",
    "owned_query_name",
    "read_query",
}
MENTIONS = re.compile(
    "|".join(
        [*READS, r"\bsnapshot\b", r"runs(?:\([^)]*\))?\.(?:admit|result|_load)\b", "FilteredRuns", "COMPUTE", "ANYONE"]
    )
)
OFFLOADERS = {"run_in_threadpool", "to_thread", "partial", "run_in_executor", "submit", "run_sync"}
SNAPSHOT_ARGUMENTS = {"artifact", "name", "viewer", "include_rows"}
CORE = {"src/artifacts/live_data.py", "src/artifacts/filtered_runs.py"}
REVIEWED = {
    "app/api/artifacts.py": {"get_data", "_data_query_answer", "_filtered_run_answer", "get_filtered_run"},
    "app/api/artifacts_reader.py": {
        "data_manifest",
        "data_snapshot",
        "data_refresh",
        "data_filtered_run",
        "data_filtered_run_result",
        "_numbers_item",
        "_viewer_result_item",
        "numbers",
    },
    "app/api/home_pins.py": {"_last_value", "_prime_value", "pin_value", "candidate_value"},
    "app/artifacts/knowledge.py": {"_live_data_block"},
    "app/chat/artifact_selection_rich.py": {
        "_NoRefresh.snapshot",
        "_NoRefresh.verification_detail",
        "_resolve_queries",
    },
    "src/artifacts/action_inputs.py": {"_from_result_id", "_from_snapshot"},
    "src/artifacts/agent_access.py": {"read_query"},
    "src/artifacts/certification_prefill.py": {"resolve"},
    "src/artifacts/number_trace.py": {"_fetch"},
    "src/artifacts/reader_data_status.py": {"status_for"},
    "src/monitoring/authority.py": {"_artifact_withheld"},
    "src/monitoring/sources.py": {"_artifact_descriptor", "_observation", "_refresh_due"},
}
MAY_COMPUTE = {"src/artifacts/audience.py", *CORE}
MAY_SERVE_ANYONE = {"app/artifacts/reader_auth.py", "src/artifacts/audience.py"}


def _name(node: ast.expr) -> str:
    if isinstance(node, ast.Call):
        return _name(node.func)
    return node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", "")


def _reads_stored_data(node: ast.Call) -> bool:
    called = _name(node.func)
    if called in READS:
        return True
    if not isinstance(node.func, ast.Attribute):
        return False
    keywords = {k.arg for k in node.keywords}
    on = _name(node.func.value).lower()
    if called == "snapshot":
        return len(node.args) + len(keywords) >= 2 and keywords <= SNAPSHOT_ARGUMENTS
    if called in ("admit", "result"):
        return "viewer" in keywords or on.endswith(("runs", "filteredruns"))
    return called == "_load" and on.endswith(("runs", "filteredruns"))


def _passes_a_read(value: ast.Attribute | ast.Name, call: ast.Call) -> bool:
    passed = _name(value)
    if passed in READS:
        return True
    if _name(call.func) not in OFFLOADERS or value not in call.args:
        return False
    if passed == "snapshot":
        return value is call.args[1 if _name(call.func) == "run_in_executor" and len(call.args) > 1 else 0]
    on = _name(value.value).lower() if isinstance(value, ast.Attribute) else ""
    viewer = any(k.arg == "viewer" for k in call.keywords)
    return passed in ("admit", "result", "_load") and (viewer or on.endswith(("runs", "filteredruns")))


def _functions(node: ast.AST, path: str = "") -> Iterator[tuple[str, ast.AST]]:
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            yield from _functions(child, f"{path}.{child.name}" if path else child.name)
        else:
            yield path, child
            yield from _functions(child, path)


def _found(source: str) -> tuple[set[str], set[str]]:
    reads, words = set(), set()
    for function, node in _functions(ast.parse(source)):
        if isinstance(node, ast.Call):
            if _reads_stored_data(node):
                reads.add(function)
            passed = [*node.args, *(k.value for k in node.keywords)]
            if any(isinstance(a, (ast.Attribute, ast.Name)) and _passes_a_read(a, node) for a in passed):
                reads.add(function)
        if isinstance(node, (ast.Name, ast.Attribute)):
            words.add(_name(node))
    return reads, words


def test_only_reviewed_functions_read_stored_live_data_or_skip_the_reader():
    unreviewed: dict[str, set[str]] = {}
    for top in ("app", "src", "services"):
        for path in (ROOT / top).rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            if not MENTIONS.search(text):
                continue
            name = path.relative_to(ROOT).as_posix()
            reads, words = _found(text)
            if name not in CORE and reads - REVIEWED.get(name, set()):
                unreviewed[name] = reads - REVIEWED.get(name, set())
            assert "COMPUTE" not in words or name in MAY_COMPUTE, name
            assert "ANYONE" not in words or name in MAY_SERVE_ANYONE, name
    assert unreviewed == {}, (
        "these functions read an artifact's stored live data: check their own reader with "
        "src.artifacts.audience.require_audience(artifact, reader=...) before adding them here"
    )


def test_the_guard_sees_every_way_to_write_the_call():
    for call in (
        "live.snapshot(artifact, name)",
        "live.snapshot(artifact=artifact, name=name)",
        "live.snapshot(artifact, name=name, viewer=v)",
        "run_in_threadpool(runs.admit, artifact, viewer=v)",
        "run_in_threadpool(live.snapshot, artifact, name)",
        "asyncio.to_thread(live.snapshot, artifact, name)",
        "partial(live.snapshot, artifact, name)",
        "to_thread(snapshot, artifact, name)",
        "loop.run_in_executor(None, live.snapshot, artifact, name)",
        "run_in_threadpool(read_query, pub, name, viewer=v)",
        "pool.submit(live.manifest_for, artifact)",
        "offload(fn=live.verification_detail)",
        "runs.result(artifact, name, key, viewer=v)",
        "FilteredRuns(live)._load(key)",
        "runs.viewer_numbers_item(artifact, rid, v)",
        "read_query(pub, name, level=level, viewer=v)",
    ):
        assert _found(f"def f():\n    return {call}\n")[0] == {"f"}, call
