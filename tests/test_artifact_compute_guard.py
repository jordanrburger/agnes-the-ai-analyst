from __future__ import annotations

import ast
from collections import Counter
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
PRODUCT_ROOTS = ("src", "app", "services", "cli", "connectors")
CORE = "src/artifacts/compute.py"
EXECUTION = frozenset({"_run", "_resolve_executable", "_viewer_entry"})
RUNNER_RUN = "runner.run"
CORE_PRIVATE = frozenset(
    {
        "_compute_admit",
        "_compute_hold",
        "_compute_hold_read_only",
        "_compute_session_rule",
        "_compute_items",
        "_compute_charge",
        "_compute_executable",
        "_compute_entry",
        "_compute_inputs_entry",
        "_compute_withheld",
        "_compute_recheck",
        "_compute_line",
        "_compute_run_all",
    }
)
CORE_TYPES = frozenset(
    {"ComputeContext", "ComputeRun", "HttpOrigin", "SessionOrigin", "PersonOrigin", "ComputeAvailability"}
)
CORE_CALLS = frozenset({"compute", "compute_one", "for_reader", "for_agent", "in_process", "for_user"})
SERVICE = "live_data_service"

ALLOWED = {
    ("app/api/artifacts.py", "_data_query_answer", "HttpOrigin"): 2,
    ("app/api/artifacts.py", "_filtered_run_answer", "HttpOrigin"): 2,
    ("app/api/artifacts_reader.py", "data_query", "ComputeContext"): 2,
    ("app/api/artifacts_reader.py", "data_query", "compute"): 1,
    ("app/api/artifacts_reader.py", "data_query", "for_reader"): 1,
    ("app/artifacts/direct_stream.py", "<module>", "ComputeRun"): 1,
    ("app/artifacts/direct_stream.py", "_lines", "ComputeRun"): 1,
    ("app/artifacts/direct_stream.py", "response", "ComputeRun"): 1,
    ("app/chat/artifact_selection_rich.py", "_resolve_queries", "SessionOrigin"): 2,
    ("src/artifacts/agent_access.py", "_context", "ComputeContext"): 3,
    ("src/artifacts/agent_access.py", "_context", "HttpOrigin"): 2,
    ("src/artifacts/agent_access.py", "_context", "for_agent"): 1,
    ("src/artifacts/agent_access.py", "_context", "in_process"): 1,
    ("src/artifacts/agent_access.py", "_fresh_read", "compute_one"): 1,
    ("src/artifacts/agent_access.py", "_origin_request", "HttpOrigin"): 2,
    ("src/artifacts/agent_access.py", "_origin_request", "SessionOrigin"): 2,
    ("src/artifacts/agent_access.py", "_require_policy", "HttpOrigin"): 2,
    ("src/artifacts/agent_access.py", "_require_policy", "PersonOrigin"): 2,
    ("src/artifacts/agent_access.py", "_require_policy", "SessionOrigin"): 2,
    ("src/artifacts/agent_access.py", "chat_query", "compute_one"): 1,
    ("src/artifacts/agent_access.py", "run_variant", "HttpOrigin"): 2,
    ("src/artifacts/agent_access.py", "run_variant", "compute_one"): 1,
    ("src/artifacts/certified_input_live.py", "_compute", "_run"): 1,
    ("src/artifacts/filtered_runs.py", "FilteredRuns._execute", "_run"): 2,
    ("src/artifacts/filtered_runs.py", "FilteredRuns._execute_params", "_run"): 1,
    ("src/artifacts/live_data.py", "LiveDataService._executable_sql", "_resolve_executable"): 1,
    ("src/artifacts/live_data.py", "LiveDataService._run", "runner.run"): 1,
    ("src/artifacts/live_data.py", "LiveDataService._run_viewer_refresh", "_viewer_entry"): 1,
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
    def __init__(self, rel: str) -> None:
        self.rel = rel
        self.scope: list[str] = []
        self.classes: list[tuple[str, frozenset[str], frozenset[str]]] = []
        self.references: Counter = Counter()
        self.bypasses: list[str] = []
        self.services: Counter = Counter()
        self.attributed: set[int] = set()

    def _qualname(self) -> str:
        return ".".join(self.scope) or "<module>"

    def _seen(self, name: str, node: ast.AST, receiver: ast.expr | None) -> None:
        if name in CORE_PRIVATE:
            self.bypasses.append(f"{self.rel}:{getattr(node, 'lineno', 0)} reaches the core's private {name}")
            return
        if name in EXECUTION and isinstance(receiver, ast.Name) and receiver.id == "self" and self._own_method(name):
            return
        self.references[(self.rel, self._qualname(), name)] += 1

    def _own_method(self, name: str) -> bool:
        if not self.classes:
            return False
        cls, defined, bases = self.classes[-1]
        if cls == "LiveDataService":
            return False
        return name in defined and not any("LiveDataService" in base for base in bases)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        defined = frozenset(
            item.name for item in node.body if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
        )
        bases = frozenset(ast.unparse(base) for base in node.bases)
        self.scope.append(node.name)
        self.classes.append((node.name, defined, bases))
        self.generic_visit(node)
        self.classes.pop()
        self.scope.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for alias in node.names:
            if alias.name in CORE_TYPES or alias.name in CORE_PRIVATE:
                self._seen(alias.name, node, None)

    def visit_Name(self, node: ast.Name) -> None:
        if node.id in CORE_TYPES:
            self._seen(node.id, node, None)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if node.attr in EXECUTION or node.attr in CORE_PRIVATE or node.attr in CORE_TYPES or node.attr in CORE_CALLS:
            self._seen(node.attr, node, node.value)
        if node.attr == "run" and isinstance(node.value, ast.Attribute) and node.value.attr == "runner":
            self._seen(RUNNER_RUN, node, node.value)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        named = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
        if named == "getattr" and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
            literal = node.args[1].value
            if isinstance(literal, str) and (
                literal in EXECUTION or literal in CORE_PRIVATE or literal in CORE_TYPES or literal in CORE_CALLS
            ):
                self._seen(literal, node, node.args[0])
        if named == "attribute" and len(node.args) >= 2:
            first = node.args[0]
            if isinstance(first, ast.Call) and _called_name(first) == SERVICE and _names_a_consumer(node.args[1]):
                self.attributed.add(id(first))
        if named == SERVICE and id(node) not in self.attributed:
            self.services[(self.rel, self._qualname())] += 1
        self.generic_visit(node)


def _called_name(call: ast.Call) -> str:
    func = call.func
    return func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""


def _names_a_consumer(consumer: ast.expr) -> bool:
    from app.observability.metrics import ARTIFACT_LEDGER_CONSUMERS

    if isinstance(consumer, ast.Constant):
        return consumer.value in ARTIFACT_LEDGER_CONSUMERS and consumer.value != "unattributed"
    if isinstance(consumer, ast.Name):
        return consumer.id == "consumer"
    return isinstance(consumer, ast.Call) and _called_name(consumer) == "ledger_consumer"


def _scan_source(rel: str, source: str) -> _Scanner:
    scanner = _Scanner(rel)
    scanner.visit(ast.parse(source))
    return scanner


def _scan() -> tuple[Counter, list[str], Counter]:
    references: Counter = Counter()
    bypasses: list[str] = []
    services: Counter = Counter()
    for root in PRODUCT_ROOTS:
        for path in sorted((REPO_ROOT / root).rglob("*.py")):
            rel = path.relative_to(REPO_ROOT).as_posix()
            if rel == CORE:
                continue
            scanner = _scan_source(rel, path.read_text(encoding="utf-8"))
            references.update(scanner.references)
            bypasses.extend(scanner.bypasses)
            services.update(scanner.services)
    return references, bypasses, services


def test_no_new_caller_runs_artifact_queries_outside_the_compute_core():
    references, bypasses, _services = _scan()
    assert bypasses == []
    assert dict(references) == ALLOWED


def test_every_service_that_can_reach_the_per_reader_ledger_names_its_consumer():
    _references, _bypasses, services = _scan()
    assert dict(services) == UNATTRIBUTED_SERVICES


BYPASSES = {
    "planted_in_one_function": (
        "from src.artifacts.live_data import live_data_service\n"
        "from src.artifacts import compute\n"
        "def read_numbers(artifact, viewer, query):\n"
        "    live = live_data_service()\n"
        "    live._run(query, viewer, sql='SELECT 1')\n"
        "    compute.ArtifactCompute(live)._compute_entry(query, artifact=artifact, viewer=viewer)\n"
        "    compute.ComputeContext(artifact=artifact, user=viewer, level='read', claims={}, current_version=1,"
        " origin=compute.SessionOrigin('s'))\n",
        {"_run": 1, "ComputeContext": 1, "SessionOrigin": 1},
        1,
        1,
    ),
    "a_live_service_passed_in_without_any_import": (
        "from src.artifacts import compute\n"
        "def read_numbers(artifact, viewer, query, live):\n"
        "    live._run(query, viewer, sql='SELECT 1')\n"
        "    compute.ArtifactCompute(live)._compute_entry(query, artifact=artifact, viewer=viewer)\n"
        "    compute.ComputeContext(artifact=artifact, user=viewer, level='read', claims={}, current_version=1,"
        " origin=None)\n",
        {"_run": 1, "ComputeContext": 1},
        1,
        0,
    ),
    "a_module_alias_import": (
        "import src.artifacts.live_data as ld\ndef f(q, v):\n    ld.live_data_service()._run(q, v, sql='SELECT 1')\n",
        {"_run": 1},
        0,
        1,
    ),
    "a_from_package_import": (
        "from src.artifacts import live_data\n"
        "def f(q, v):\n"
        "    live_data.live_data_service()._run(q, v, sql='SELECT 1')\n",
        {"_run": 1},
        0,
        1,
    ),
    "a_parameter_with_no_import": (
        "def f(live, q, v):\n    return live._viewer_entry(q, v)\n",
        {"_viewer_entry": 1},
        0,
        0,
    ),
    "getattr_with_a_literal": (
        "from src.artifacts.live_data import live_data_service\n"
        "def f(q, v, core):\n"
        "    getattr(live_data_service(), '_run')(q, v)\n"
        "    getattr(core, '_compute_entry')(q)\n",
        {"_run": 1},
        1,
        1,
    ),
    "a_subclass_using_the_inherited_runner": (
        "from src.artifacts.live_data import LiveDataService\n"
        "class Shortcut(LiveDataService):\n"
        "    def numbers(self, q, v):\n"
        "        return self._run(q, v, sql='SELECT 1')\n"
        "    def _run(self, q, v, sql):\n"
        "        return super()._run(q, v, sql=sql)\n"
        "class Plain:\n"
        "    def go(self, q):\n"
        "        return self._viewer_entry(q)\n",
        {"_run": 2, "_viewer_entry": 1},
        0,
        0,
    ),
    "the_runner_called_directly": (
        "from src.artifacts.live_data import live_data_service\n"
        "def f(q, v):\n"
        "    live_data_service().runner.run('SELECT 1', user=v, max_rows=1, timeout_s=1)\n",
        {"runner.run": 1},
        0,
        1,
    ),
    "core_types_under_another_name": (
        "from src.artifacts.compute import ComputeContext as Context, PersonOrigin\n"
        "import src.artifacts.compute as c\n"
        "def f(pub, user, core):\n"
        "    Context.in_process(pub, user, origin=PersonOrigin.for_user(user))\n"
        "    Context.for_agent(pub, user, level='read', request=object())\n"
        "    core.compute_one(c.ComputeContext, 'q', purpose='agent')\n",
        {"ComputeContext": 2, "PersonOrigin": 2, "in_process": 1, "for_user": 1, "for_agent": 1, "compute_one": 1},
        0,
        0,
    ),
}


@pytest.mark.parametrize("case", sorted(BYPASSES))
def test_the_guard_catches_a_deliberately_introduced_bypass(case):
    source, references, privates, services = BYPASSES[case]
    scanner = _scan_source("app/api/new_numbers.py", source)
    found: Counter = Counter()
    for (_rel, _scope, name), count in scanner.references.items():
        found[name] += count
    assert dict(found) == references
    assert len(scanner.bypasses) == privates
    assert sum(scanner.services.values()) == services
