from __future__ import annotations

import ast
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PRODUCT_ROOTS = ("src", "app", "services", "cli", "connectors")
CORE = "src/artifacts/compute.py"
EXECUTION = frozenset({"_run", "_resolve_executable", "_viewer_entry"})
CORE_PRIVATE = frozenset({"_admit", "_items", "_charge", "_executable", "_entry", "_withheld", "_line", "_run_all"})
CORE_ONLY_TYPES = frozenset({"ComputeContext", "ComputeRun", "SessionOrigin", "HttpOrigin"})
LIVE_MODULES = ("src.artifacts.live_data", "src.artifacts.compute")

LEGACY_EXECUTION = {
    ("src/artifacts/certified_input_live.py", "_compute", "_run"): 1,
    ("src/artifacts/filtered_runs.py", "FilteredRuns._execute", "_run"): 2,
    ("src/artifacts/filtered_runs.py", "FilteredRuns._execute_params", "_run"): 1,
    ("src/artifacts/live_data.py", "LiveDataService._executable_sql", "_resolve_executable"): 1,
    ("src/artifacts/live_data.py", "LiveDataService._viewer_entry", "_resolve_executable"): 1,
    ("src/artifacts/live_data.py", "LiveDataService._viewer_entry", "_run"): 2,
    ("src/artifacts/live_data.py", "LiveDataService.check_row_cap.run", "_run"): 1,
    ("src/artifacts/live_data.py", "LiveDataService.refresh_shared", "_run"): 2,
}

UNATTRIBUTED_SERVICES = {
    ("app/api/admin_artifact_data_approvals.py", "_prepare"): 1,
    ("app/api/artifacts.py", "refresh_data"): 1,
    ("app/api/artifacts_reader.py", "_direct_open_offered_for"): 1,
    ("app/artifacts/knowledge.py", "_live_data_block"): 1,
    ("app/render/previews.py", "capture_authority"): 1,
    ("app/worker/kinds.py", "_run_artifacts_refresh"): 2,
    ("src/artifacts/data_approvals.py", "_tables_or_unknown"): 1,
    ("src/artifacts/data_approvals.py", "_tables_read"): 1,
    ("src/artifacts/prepared_numbers.py", "unmeasured_reserve"): 1,
    ("src/artifacts/service.py", "ArtifactsService._shared_data_became_stale"): 1,
    ("src/artifacts/service.py", "ArtifactsService.live_data"): 1,
}


class _Scanner(ast.NodeVisitor):
    def __init__(self, rel: str, tree: ast.Module) -> None:
        self.rel = rel
        self.scope: list[str] = []
        self.classes: list[str] = []
        self.imports_live = any(
            isinstance(node, ast.ImportFrom) and node.module in LIVE_MODULES for node in ast.walk(tree)
        )
        self.execution: Counter = Counter()
        self.bypasses: list[str] = []
        self.services: Counter = Counter()
        self.attributed: set[int] = set()

    def _qualname(self) -> str:
        return ".".join(self.scope) or "<module>"

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.scope.append(node.name)
        self.classes.append(node.name)
        self.generic_visit(node)
        self.classes.pop()
        self.scope.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        if isinstance(func, ast.Name) and func.id == "attribute" and node.args:
            first = node.args[0]
            if isinstance(first, ast.Call) and isinstance(first.func, ast.Name):
                if first.func.id == "live_data_service" and _names_a_consumer(node):
                    self.attributed.add(id(first))
        if isinstance(func, ast.Name) and func.id == "live_data_service" and id(node) not in self.attributed:
            self.services[(self.rel, self._qualname())] += 1
        if isinstance(func, ast.Name) and func.id in CORE_ONLY_TYPES:
            self.bypasses.append(f"{self.rel}:{node.lineno} builds {func.id} outside the compute core")
        if isinstance(func, ast.Attribute):
            receiver_is_self = isinstance(func.value, ast.Name) and func.value.id == "self"
            if func.attr in EXECUTION:
                if receiver_is_self and self.classes[-1:] == ["LiveDataService"]:
                    self.execution[(self.rel, self._qualname(), func.attr)] += 1
                elif not receiver_is_self and self.imports_live:
                    self.execution[(self.rel, self._qualname(), func.attr)] += 1
            if func.attr in CORE_PRIVATE and not receiver_is_self and self.imports_live:
                self.bypasses.append(f"{self.rel}:{node.lineno} calls the core's private {func.attr}")
            if func.attr in CORE_ONLY_TYPES - {"ComputeContext"} or (
                func.attr == "ComputeContext" and self.imports_live
            ):
                self.bypasses.append(f"{self.rel}:{node.lineno} builds {func.attr} outside the compute core")
        self.generic_visit(node)


def _names_a_consumer(call: ast.Call) -> bool:
    from app.observability.metrics import ARTIFACT_LEDGER_CONSUMERS

    if len(call.args) < 2:
        return False
    consumer = call.args[1]
    if isinstance(consumer, ast.Constant):
        return consumer.value in ARTIFACT_LEDGER_CONSUMERS and consumer.value != "unattributed"
    return (
        isinstance(consumer, ast.Call) and isinstance(consumer.func, ast.Name) and consumer.func.id == "ledger_consumer"
    )


def _scan_source(rel: str, source: str) -> _Scanner:
    tree = ast.parse(source)
    scanner = _Scanner(rel, tree)
    scanner.visit(tree)
    return scanner


def _scan() -> tuple[Counter, list[str], Counter]:
    execution: Counter = Counter()
    bypasses: list[str] = []
    services: Counter = Counter()
    for root in PRODUCT_ROOTS:
        for path in sorted((REPO_ROOT / root).rglob("*.py")):
            rel = path.relative_to(REPO_ROOT).as_posix()
            if rel == CORE:
                continue
            scanner = _scan_source(rel, path.read_text(encoding="utf-8"))
            execution.update(scanner.execution)
            bypasses.extend(scanner.bypasses)
            services.update(scanner.services)
    return execution, bypasses, services


def test_no_new_caller_runs_artifact_queries_outside_the_compute_core():
    execution, bypasses, _services = _scan()
    assert bypasses == []
    assert dict(execution) == LEGACY_EXECUTION


def test_every_service_that_can_reach_the_per_reader_ledger_names_its_consumer():
    _execution, _bypasses, services = _scan()
    assert dict(services) == UNATTRIBUTED_SERVICES


def test_the_guard_catches_a_deliberately_introduced_bypass():
    bypass = (
        "from src.artifacts.live_data import live_data_service\n"
        "from src.artifacts import compute\n"
        "def read_numbers(artifact, viewer, query):\n"
        "    live = live_data_service()\n"
        "    live._run(query, viewer, sql='SELECT 1')\n"
        "    compute.ArtifactCompute(live)._entry(query, artifact=artifact, viewer=viewer)\n"
        "    compute.ComputeContext(artifact=artifact, user=viewer, level='read', claims={}, current_version=1,"
        " origin=compute.SessionOrigin(None))\n"
    )
    scanner = _scan_source("app/api/new_numbers.py", bypass)
    assert dict(scanner.execution) == {("app/api/new_numbers.py", "read_numbers", "_run"): 1}
    assert len(scanner.bypasses) == 3
    assert dict(scanner.services) == {("app/api/new_numbers.py", "read_numbers"): 1}
