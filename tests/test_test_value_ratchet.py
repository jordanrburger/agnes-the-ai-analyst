from __future__ import annotations

import ast
import functools
import json
import re
import textwrap
from collections import defaultdict
from pathlib import Path

import pytest

pytestmark = pytest.mark.timeout(300)

REPO_ROOT = Path(__file__).resolve().parents[1]
FROZEN_PATH = Path(__file__).with_name("test_value_ratchet_frozen.json")
TEST_ROOTS = ("tests", "connectors")
PRODUCT_ROOTS = ("app", "src", "cli", "connectors", "services", "web", "scripts")
SOURCE_SUFFIXES = (".py", ".js", ".mjs", ".ts", ".tsx", ".jsx", ".html", ".css", ".j2", ".jinja", ".jinja2", ".sh")
ASSERTING_CALL = re.compile(r"^_*(assert|expect|check|verify|ensure|fail)")
RAISING_HELPERS = frozenset({"raises", "warns", "deprecated_call"})
TEXT_READERS = frozenset({"read_text", "read_bytes", "read"})
SCANNERS = frozenset({"glob", "rglob", "iterdir", "walk", "listdir", "scandir"})
SYNTAX_ANALYSERS = frozenset({"parse", "walk", "iter_child_nodes"})
READ_TOKENS = ("read_text", "read_bytes", "getsource", ".read(")
PRODUCT_PATH = re.compile(r"(^|/)(" + "|".join(PRODUCT_ROOTS) + r")/")
SUBPROCESS_CALLS = frozenset({"run", "Popen", "call", "check_call", "check_output"})
WHOLE_ROW_READ = re.compile(r"\bselect\s+(?:\w+\.)?\*|\bto_jsonb\(\s*\w+\s*\)|\brow_to_json\(", re.IGNORECASE)
MIGRATION_CALLS = frozenset({"upgrade", "downgrade", "ensure_pg_at_head", "stamp"})
EQUALITY_ASSERTS = frozenset({"assertEqual", "assertDictEqual", "assertListEqual", "assertCountEqual"})
LITERAL = re.compile(
    r"""\"\"\"[\s\S]*?\"\"\"|'\'\'[\s\S]*?'\'\'|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|\b\d[\d_]*(?:\.\d+)?\b"""
)
CATEGORIES = (
    "no_assertion",
    "duplicate_body",
    "near_duplicate_body",
    "single_file_source_grep",
    "fixed_sleep",
    "subprocess_call",
    "own_create_app",
    "whole_row_across_migration",
)

FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef


def _call_name(func: ast.expr) -> str | None:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _is_tautology(test: ast.expr) -> bool:
    if isinstance(test, ast.Constant):
        return bool(test.value)
    if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.Or):
        return any(isinstance(value, ast.Constant) and bool(value.value) for value in test.values)
    if isinstance(test, ast.Compare) and len(test.ops) == 1:
        left, right, op = test.left, test.comparators[0], test.ops[0]
        if (
            isinstance(op, (ast.Eq, ast.Is, ast.GtE, ast.LtE))
            and type(left) is type(right)
            and ast.dump(left) == ast.dump(right)
            and not any(isinstance(node, ast.Call) for node in ast.walk(left))
        ):
            return True
        return (
            isinstance(op, ast.GtE)
            and isinstance(right, ast.Constant)
            and right.value == 0
            and isinstance(left, ast.Call)
            and _call_name(left.func) == "len"
        )
    return False


def _sleeps_zero(call: ast.Call) -> bool:
    delays = [*call.args[:1], *(kw.value for kw in call.keywords if kw.arg == "delay")]
    return bool(delays) and isinstance(delays[0], ast.Constant) and delays[0].value == 0


def _names_in(node: ast.AST) -> set[str]:
    return {sub.id for sub in ast.walk(node) if isinstance(sub, ast.Name)}


def _local_values(node: ast.AST, walked: list[ast.AST] | None = None) -> dict[str, list[ast.expr]]:
    values: dict[str, list[ast.expr]] = defaultdict(list)
    for sub in ast.walk(node) if walked is None else walked:
        if isinstance(sub, ast.Assign):
            for target in sub.targets:
                if isinstance(target, ast.Name):
                    values[target.id].append(sub.value)
        elif isinstance(sub, (ast.AnnAssign, ast.NamedExpr)) and isinstance(sub.target, ast.Name) and sub.value:
            values[sub.target.id].append(sub.value)
    return dict(values)


def _imports_from(nodes: list[ast.stmt] | list[ast.AST]) -> dict[str, str]:
    found: dict[str, str] = {}
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    found[alias.asname] = alias.name
        elif isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                found[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return found


def _analyses_syntax(call: ast.Call) -> bool:
    func = call.func
    return (
        isinstance(func, ast.Attribute)
        and isinstance(func.value, ast.Name)
        and func.value.id == "ast"
        and func.attr in SYNTAX_ANALYSERS
    )


class _Module:
    def __init__(self, path: Path, text: str, tree: ast.Module):
        self.rel = path.relative_to(REPO_ROOT).as_posix()
        self.lines = text.splitlines()
        self.tree = tree
        self.functions: dict[str, FunctionNode] = {}
        self.constants: dict[str, ast.expr] = {}
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.functions[node.name] = node
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        self.constants[target.id] = node.value
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
                self.constants[node.target.id] = node.value
        self.imported_from = _imports_from(tree.body)
        self._helper_asserts: dict[int, bool] = {}
        self.reads_text = any(token in text for token in READ_TOKENS)
        self.source_names = self._find_source_names() if self.reads_text else set()
        self.reads_rows = bool(WHOLE_ROW_READ.search(text))
        self._row_helpers: set[str] = set()
        self._row_constants: set[str] = set()
        self._migration_names: set[str] = set(MIGRATION_CALLS)
        if self.reads_rows:
            self._row_constants = {name for name, value in self.constants.items() if self._has_row_read(value)}
            for name, helper in self.functions.items():
                if name.startswith("test"):
                    continue
                if self._has_row_read(helper):
                    self._row_helpers.add(name)
                if any(
                    isinstance(sub, ast.Call) and _call_name(sub.func) in MIGRATION_CALLS for sub in ast.walk(helper)
                ):
                    self._migration_names.add(name)

    def tests(self):
        for node in self.tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
                yield None, node
            elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith("test"):
                        yield node, item

    def nodeid(self, cls: ast.ClassDef | None, fn: FunctionNode) -> str:
        return f"{self.rel}::{cls.name}::{fn.name}" if cls else f"{self.rel}::{fn.name}"

    def _strings(self, expr: ast.AST, local: dict[str, list[ast.expr]], depth: int = 0) -> list[str]:
        found: list[str] = []
        for sub in ast.walk(expr):
            if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                found.append(sub.value)
            elif isinstance(sub, ast.Name) and depth < 3:
                module_value = self.constants.get(sub.id)
                values = local.get(sub.id) or ([module_value] if module_value is not None else [])
                for value in values:
                    found.extend(self._strings(value, local, depth + 1))
        return found

    def _names_product_file(self, expr: ast.AST, local: dict[str, list[ast.expr]]) -> bool:
        strings = self._strings(expr, local)
        joined = "/".join(part.strip("/") for part in strings)
        return bool(PRODUCT_PATH.search(joined)) and any(part.endswith(SOURCE_SUFFIXES) for part in strings)

    def _scans_source(self, call: ast.Call, local: dict[str, list[ast.expr]]) -> bool:
        strings = [part.strip("/") for part in self._strings(call, local)]
        return any(part.endswith(SOURCE_SUFFIXES) or part in PRODUCT_ROOTS for part in strings) or bool(
            PRODUCT_PATH.search("/".join(strings))
        )

    def _reads_source(self, node: ast.AST, local: dict[str, list[ast.expr]] | None = None) -> bool:
        local = _local_values(node) if local is None else local
        for sub in ast.walk(node):
            if not isinstance(sub, ast.Call):
                continue
            name = _call_name(sub.func)
            if name == "getsource":
                return True
            if (
                name in TEXT_READERS
                and isinstance(sub.func, ast.Attribute)
                and self._names_product_file(sub.func.value, local)
            ):
                return True
        return False

    def _find_source_names(self) -> set[str]:
        candidates: dict[str, ast.AST] = dict(self.constants)
        candidates.update((name, fn) for name, fn in self.functions.items() if not name.startswith("test"))
        mentioned = {name: _names_in(node) for name, node in candidates.items()}
        names = {name for name, node in candidates.items() if self._reads_source(node)}
        changed = True
        while changed:
            changed = False
            for name, used in mentioned.items():
                if name not in names and used & names:
                    names.add(name)
                    changed = True
        return names

    def asserts(self, cls: ast.ClassDef | None, fn: ast.AST, seen: set[int] | None = None) -> bool:
        seen = seen if seen is not None else {id(fn)}
        methods = (
            {item.name: item for item in cls.body if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))}
            if cls
            else {}
        )
        nested: dict[str, FunctionNode] = {}
        used: set[str] = set()
        called: set[str] = set()
        called_methods: set[str] = set()
        stack = list(ast.iter_child_nodes(fn))
        while stack:
            sub = stack.pop()
            if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                nested[sub.name] = sub
                continue
            if isinstance(sub, (ast.ClassDef, ast.Lambda)):
                continue
            if isinstance(sub, ast.Assert) and not _is_tautology(sub.test):
                return True
            if isinstance(sub, ast.Raise) and sub.exc is not None and "AssertionError" in ast.unparse(sub.exc):
                return True
            if isinstance(sub, ast.Name):
                used.add(sub.id)
            elif isinstance(sub, ast.Call):
                name = _call_name(sub.func)
                if name is not None:
                    if ASSERTING_CALL.match(name) or name in RAISING_HELPERS:
                        return True
                    if isinstance(sub.func, ast.Name):
                        called.add(name)
                    elif (
                        isinstance(sub.func, ast.Attribute)
                        and isinstance(sub.func.value, ast.Name)
                        and sub.func.value.id in ("self", "cls")
                    ):
                        called_methods.add(name)
            stack.extend(ast.iter_child_nodes(sub))
        helpers: list[ast.AST] = [inner for name, inner in nested.items() if name in used]
        helpers += [self.functions[name] for name in called if name not in nested and name in self.functions]
        helpers += [methods[name] for name in called_methods if name in methods]
        for helper in helpers:
            key = id(helper)
            if key not in self._helper_asserts:
                if key in seen:
                    continue
                seen.add(key)
                self._helper_asserts[key] = self.asserts(cls, helper, seen)
            if self._helper_asserts[key]:
                return True
        return False

    def single_file_source_grep(self, fn: FunctionNode, walked: list[ast.AST]) -> bool:
        if not self.reads_text:
            return False
        names = {arg.arg for arg in fn.args.args}
        local = _local_values(fn, walked)
        reads = False
        assigns: list[tuple[list[ast.expr], ast.expr]] = []
        asserts: list[ast.Assert] = []
        for sub in walked:
            if isinstance(sub, ast.Name):
                names.add(sub.id)
            elif isinstance(sub, ast.Call):
                name = _call_name(sub.func)
                if (name in SCANNERS and self._scans_source(sub, local)) or _analyses_syntax(sub):
                    return False
                reads = reads or name in TEXT_READERS or name == "getsource"
            elif isinstance(sub, ast.Assign):
                assigns.append((sub.targets, sub.value))
            elif isinstance(sub, (ast.AnnAssign, ast.NamedExpr)) and sub.value is not None:
                assigns.append(([sub.target], sub.value))
            elif isinstance(sub, ast.Assert):
                asserts.append(sub)
        tainted = names & self.source_names
        if not asserts or not (reads or tainted):
            return False
        sources = [(targets, _names_in(value), self._reads_source(value, local)) for targets, value in assigns]
        for _ in range(2):
            for targets, used, reads_source in sources:
                if reads_source or used & tainted:
                    for target in targets:
                        tainted.update(_names_in(target))
        for check in asserts:
            has_literal = any(isinstance(c, ast.Constant) and isinstance(c.value, str) for c in ast.walk(check.test))
            if has_literal and (_names_in(check.test) & tainted or self._reads_source(check.test, local)):
                return True
        return False

    def _called(self, walked: list[ast.AST]) -> list[tuple[str, ast.Call]]:
        called: list[tuple[str, ast.Call]] = []
        imported = {**self.imported_from, **_imports_from(walked)}
        for sub in walked:
            if not isinstance(sub, ast.Call):
                continue
            func = sub.func
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
                called.append((f"{imported.get(func.value.id, func.value.id)}.{func.attr}", sub))
            elif isinstance(func, ast.Attribute):
                called.append((func.attr, sub))
            elif isinstance(func, ast.Name):
                called.append((imported.get(func.id, func.id), sub))
        return called

    def slow_patterns(self, walked: list[ast.AST]) -> set[str]:
        found: set[str] = set()
        for name, call in self._called(walked):
            if name == "time.sleep" or (name == "asyncio.sleep" and not _sleeps_zero(call)):
                found.add("fixed_sleep")
            elif name.startswith("subprocess.") and name.split(".", 1)[1] in SUBPROCESS_CALLS:
                found.add("subprocess_call")
            elif name.split(".")[-1] == "create_app":
                found.add("own_create_app")
        return found

    def _has_row_read(self, node: ast.AST) -> bool:
        for sub in ast.walk(node):
            if isinstance(sub, ast.Constant) and isinstance(sub.value, str) and WHOLE_ROW_READ.search(sub.value):
                return True
            if isinstance(sub, ast.Call) and _call_name(sub.func) in self._row_helpers:
                return True
            if isinstance(sub, ast.Name) and sub.id in self._row_constants:
                return True
        return False

    def whole_row_across_migration(self, walked: list[ast.AST]) -> bool:
        if not self.reads_rows:
            return False
        migrations = [
            sub.lineno for sub in walked if isinstance(sub, ast.Call) and _call_name(sub.func) in self._migration_names
        ]
        if not migrations:
            return False
        reads: dict[str, list[int]] = defaultdict(list)
        for sub in walked:
            if isinstance(sub, (ast.Assign, ast.AnnAssign)) and sub.value is not None and self._has_row_read(sub.value):
                targets = sub.targets if isinstance(sub, ast.Assign) else [sub.target]
                for name in set().union(*map(_names_in, targets)):
                    reads[name].append(sub.lineno)
        if not reads:
            return False

        def read_before_migration(side: ast.expr, line: int) -> bool:
            for name in _names_in(side) & reads.keys():
                earlier = [assigned for assigned in reads[name] if assigned < line]
                if earlier and any(max(earlier) < migration < line for migration in migrations):
                    return True
            return False

        def whole_rows(side: ast.expr) -> bool:
            return bool(_names_in(side) & reads.keys()) or self._has_row_read(side)

        for sub in walked:
            if isinstance(sub, ast.Compare) and any(isinstance(op, (ast.Eq, ast.NotEq)) for op in sub.ops):
                sides = [sub.left, *sub.comparators]
            elif isinstance(sub, ast.Call) and _call_name(sub.func) in EQUALITY_ASSERTS and len(sub.args) >= 2:
                sides = list(sub.args[:2])
            else:
                continue
            for index, side in enumerate(sides):
                if read_before_migration(side, sub.lineno) and any(
                    whole_rows(other) for other_index, other in enumerate(sides) if other_index != index
                ):
                    return True
        return False

    def _text(self, first: int, last: int) -> str:
        return textwrap.dedent("\n".join(line.rstrip() for line in self.lines[first - 1 : last]))

    def shape(self, cls: ast.ClassDef | None, fn: FunctionNode) -> str:
        start = min([fn.lineno, *(d.lineno for d in fn.decorator_list)])
        body = fn.body
        if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and len(body) > 1:
            head = self._text(start, fn.body[0].lineno - 1)
            rest = self._text(body[1].lineno, fn.end_lineno or fn.lineno)
            text = f"{head}\n{rest}"
        else:
            text = self._text(start, fn.end_lineno or fn.lineno)
        text = text.replace(f"def {fn.name}(", "def _(", 1)
        if cls is None:
            return text
        context = [
            self._text(item.lineno, item.end_lineno or item.lineno)
            for item in cls.body
            if not (isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith("test"))
        ]
        return "\n".join(
            [", ".join(map(ast.unparse, cls.bases)), *map(ast.unparse, cls.decorator_list), *context, text]
        )


def _test_files():
    for root in TEST_ROOTS:
        yield from sorted((REPO_ROOT / root).rglob("test_*.py"))


@functools.cache
def detect() -> dict[str, dict[str, tuple[str, ...]]]:
    found: dict[str, dict[str, list[str]]] = {category: defaultdict(list) for category in CATEGORIES}
    by_shape: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
    by_near_shape: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
    for path in _test_files():
        try:
            text = path.read_text(encoding="utf-8")
            module = _Module(path, text, ast.parse(text))
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
        for cls, fn in module.tests():
            nodeid = module.nodeid(cls, fn)
            walked = list(ast.walk(fn))
            if not module.asserts(cls, fn):
                found["no_assertion"][module.rel].append(nodeid)
            if module.single_file_source_grep(fn, walked):
                found["single_file_source_grep"][module.rel].append(nodeid)
            for category in module.slow_patterns(walked):
                found[category][module.rel].append(nodeid)
            if module.whole_row_across_migration(walked):
                found["whole_row_across_migration"][module.rel].append(nodeid)
            takes_fixtures = any(arg.arg not in ("self", "cls") for arg in fn.args.args)
            scope = module.rel if takes_fixtures or cls is not None else ""
            shape = module.shape(cls, fn)
            by_shape[(scope, shape)].append((nodeid, module.rel))
            by_near_shape[(module.rel, LITERAL.sub("_", shape))].append((nodeid, shape))
    for members in by_shape.values():
        for nodeid, rel in sorted(members)[1:]:
            found["duplicate_body"][rel].append(nodeid)
    for (rel, _), near in by_near_shape.items():
        first_per_shape: dict[str, str] = {}
        for nodeid, shape in sorted(near):
            first_per_shape.setdefault(shape, nodeid)
        for nodeid in sorted(first_per_shape.values())[1:]:
            found["near_duplicate_body"][rel].append(nodeid)
    return {
        category: {rel: tuple(sorted(ids)) for rel, ids in sorted(per_file.items())}
        for category, per_file in found.items()
    }


def frozen() -> dict[str, dict[str, int]]:
    data = json.loads(FROZEN_PATH.read_text(encoding="utf-8"))
    return {category: dict(data.get(category, {})) for category in CATEGORIES}


_FIX = {
    "no_assertion": (
        "assert nothing, so they pass whatever the code does. Assert the outcome the use case "
        "depends on: a response, a stored row, a rendered value, a raised error."
    ),
    "duplicate_body": (
        "repeat the body of another test. Add the new case as a parametrize row of the existing test instead of copying it."
    ),
    "near_duplicate_body": (
        "repeat another test of the same file with only literals changed. Make them rows of one parametrize table."
    ),
    "single_file_source_grep": (
        "read one source file and assert that a string is or is not in it. They pin the text of the "
        "code, not its behaviour, and keep passing when the behaviour breaks. Drive the behaviour "
        "through its surface instead: an HTTP call, the CLI, the rendered page."
    ),
    "fixed_sleep": (
        "wait for a fixed time. Wait for the condition with a deadline instead; a test whose subject "
        "is time uses an injected or frozen clock."
    ),
    "subprocess_call": (
        "start a process. Call the code directly, or the CLI through CliRunner. A process belongs in a "
        "test only when the process boundary is what it tests, and the PR says so."
    ),
    "own_create_app": (
        "build their own app (~430 ms each). Request the shared_app or seeded_app fixture; seeded_app_fresh "
        "is for a test that runs the ASGI lifespan."
    ),
    "whole_row_across_migration": (
        "read whole rows (SELECT *, to_jsonb(t), row_to_json) before a migration call (upgrade, downgrade, "
        "stamp, ensure_pg_at_head) and compare them with whole rows read after it. Every later migration that "
        "adds a column breaks such a test (tests/db_pg/test_startup_revision_check.py broke on four PRs until "
        "#8952). Compare only the columns the test seeded: name them in both SELECTs, or compare a dict of "
        "those keys taken from each row."
    ),
}


PROCESS_BOUNDARIES = {
    "tests/test_usage_reset_all_batching.py": (
        "a reset over 200k rows must not crash the process; the batching itself has an in-process test"
    ),
    "tests/test_orchestrator_ducklake.py": "measures the peak memory of an ingest under a 200 MB DuckLake budget, isolated in its own process",
    "tests/test_auto_upgrade_role_split.py": "runs the bash harness of the upgrade script",
    "tests/test_overlay_write_lock.py": "lock contention between two processes",
    "tests/test_feature_coverage.py": "runs pytest itself with the trace plugin loaded",
}


def _grown(category: str) -> str:
    allowed = frozen()[category]
    grown = {rel: ids for rel, ids in detect()[category].items() if len(ids) > allowed.get(rel, 0)}
    if not grown:
        return ""
    return f"New tests that {_FIX[category]}\n" + "\n".join(
        f"{rel}: {len(ids)} such tests, {allowed.get(rel, 0)} allowed\n" + "\n".join(f"  - {nodeid}" for nodeid in ids)
        for rel, ids in grown.items()
    )


def test_no_new_test_repeats_a_frozen_antipattern():
    problems = [text for text in map(_grown, CATEGORIES) if text]
    assert not problems, (
        "\n\n".join(problems)
        + f"\n\nThe allowed counts in {FROZEN_PATH.name} only shrink. Raising one needs a reviewer to agree in the PR."
    )


def test_frozen_counts_match_the_suite():
    found = detect()
    loose = sorted(
        f"{category}: {rel} allows {count}, has {len(found[category].get(rel, ()))}"
        for category, per_file in frozen().items()
        for rel, count in per_file.items()
        if len(found[category].get(rel, ())) < count
    )
    assert not loose, (
        f"Lower these counts in {FROZEN_PATH.name} to what the suite has now, so a fixed test "
        "cannot be replaced by a new one:\n" + "\n".join(f"  - {item}" for item in loose)
    )


def test_process_boundaries_still_start_a_process():
    starting = detect()["subprocess_call"]
    stale = sorted(rel for rel in PROCESS_BOUNDARIES if rel not in starting)
    assert not stale, "These files no longer start a process; remove them from PROCESS_BOUNDARIES:\n" + "\n".join(
        f"  - {rel}" for rel in stale
    )
