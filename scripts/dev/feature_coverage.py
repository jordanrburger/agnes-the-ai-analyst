#!/usr/bin/env python3
from __future__ import annotations

import argparse
import ast
import functools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

API_DIR = "app/api"
API_SKIP = frozenset({"app/api/mcp/foundation_tools.py"})
MCP_TOOLS_FILE = "app/api/mcp/foundation_tools.py"
MCP_REGISTER = "register_foundation_tools"
MCP_DECORATOR = "tool"
CLI_DIR = "cli/commands"
CLI_MAIN = "cli/main.py"
CLI_ROOT = "agnes"
CONNECTORS_DIR = "connectors"
SPA_PAGES_DIR = "web/pages"
SPA_ROUTE_KEY = "route"
SPA_ROUTES_DIR = "web/src/routes"
SPA_ROUTE_SUFFIXES = (".tsx", ".ts")
WEB_ROUTER_FILE = "app/web/server_routes.py"
WORKER_DIR = "app/worker"
WORKER_GLOB = "kinds*.py"
WORKER_IMPL_PREFIX = "app.worker.kinds_"
JOB_KIND_CALL = "JobKind"
ROUTER_CALL = "APIRouter"
HTML_RESPONSE = "HTMLResponse"
CLI_DECORATORS = frozenset({"command", "callback"})
HTTP_METHODS = frozenset({"get", "post", "put", "patch", "delete", "head", "options", "websocket", "api_route"})
AREAS = ("api", "cli", "connector", "mcp", "page", "job")
TEST_TOPS = ("tests", "connectors", "web")
SKIP_DIRS = frozenset({"node_modules", "__pycache__", ".venv", "dist", "build", "snapshots"})
WEB_TEST_SUFFIXES = (".test.ts", ".test.tsx", ".spec.ts")
CLI_INVOKE_MARKERS = ("invoke(", "CliRunner")
MCP_MARKER = "mcp"
ARTIFACT_NAME = "feature-coverage"
ARTIFACT_FILE = "feature-coverage.json"
ARTIFACT_PAGE_SIZE = 100
ARTIFACT_BRANCH = "main"
LANDED_STATUSES = frozenset({"identical", "behind"})
MISSING_COMMIT_ERRORS = ("(HTTP 404)", "(HTTP 422)")
SCHEMA_VERSION = 1
EVIDENCE_SHOWN = 3
PROXY_SWEEP_LIMIT = 25
ADVICE_COVERED = "covered: extend an existing test only if your change is a named exception"
ADVICE_UNCOVERED = "not covered: add basic coverage — the main use case, one refusal, one boundary — a handful of tests"
PROXY_RULE = (
    "a test file names the feature's module, route, command or name; "
    f"a file naming more than {PROXY_SWEEP_LIMIT} features is a sweep and does not count"
)
SPA_NOTE = "SPA pages share one server handler, so they are matched by proxy in every mode"

MODULE_REF = re.compile(r"\b((?:app|cli|connectors)(?:[./][A-Za-z_]\w*)+)")
FROM_IMPORT = re.compile(r"from\s+((?:app|cli|connectors)(?:\.\w+)*)\s+import\s+\(?\s*([\w\s,]+)")
STRING_LITERALS = (
    re.compile(r'"([^"\\\n]{1,300})"'),
    re.compile(r"'([^'\\\n]{1,300})'"),
    re.compile(r"`([^`\\\n]{1,300})`"),
)
INVOKE_HEAD = re.compile(r"\[\s*[\"']([a-z][\w-]*)[\"'](?:\s*,\s*[\"']([a-z][\w-]*)[\"'])?")
URL_HOST = re.compile(r"^https?://[^/]+(?=/)")
PATH_PARAM = re.compile(r"\$?\{[^}]*\}")
SPA_SPLAT = re.compile(r"(?<=/)\$(?=/|$)")


STATEMENT_NODES = (ast.stmt, ast.excepthandler, ast.match_case)
PathEntry = tuple[tuple[str, ...], bool, str]


class CoverageUnavailable(Exception):
    pass


@dataclass
class Feature:
    name: str
    area: str
    files: list[str]
    functions: list[str]
    entries: list[str] = field(default_factory=list)
    routes: dict[str, list[str]] = field(default_factory=dict)
    modules: list[str] = field(default_factory=list)
    paths: list[str] = field(default_factory=list)
    words: list[str] = field(default_factory=list)
    idents: list[str] = field(default_factory=list)
    commands: list[str] = field(default_factory=list)
    traceable: bool = True


@functools.cache
def parse(root: Path, rel: str) -> ast.Module | None:
    try:
        return ast.parse((root / rel).read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError, ValueError):
        return None


def qualnames(tree: ast.AST) -> dict[ast.AST, str]:
    names: dict[ast.AST, str] = {}

    def visit(nodes: list[ast.AST], prefix: str) -> None:
        for node in nodes:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                names[node] = prefix + node.name
                visit(node.body, f"{prefix}{node.name}.<locals>.")
            elif isinstance(node, ast.ClassDef):
                visit(node.body, f"{prefix}{node.name}.")
            else:
                visit([c for c in ast.iter_child_nodes(node) if isinstance(c, STATEMENT_NODES)], prefix)

    visit([c for c in ast.iter_child_nodes(tree) if isinstance(c, STATEMENT_NODES)], "")
    return names


def ids_within(rel: str, node: ast.AST, names: dict[ast.AST, str]) -> list[str]:
    return sorted({f"{rel}::{names[n]}" for n in ast.walk(node) if n in names})


def module_name(rel: str) -> str:
    return rel.removesuffix(".py").removesuffix("/__init__").replace("/", ".")


def const_str(node: ast.AST | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def keyword(call: ast.Call, name: str) -> ast.AST | None:
    return next((k.value for k in call.keywords if k.arg == name), None)


def call_name(func: ast.AST) -> str:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""


def python_files(root: Path, top: str) -> list[str]:
    base = root / top
    found = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            if name.endswith(".py"):
                found.append((Path(dirpath) / name).relative_to(root).as_posix())
    return found


def router_prefixes(tree: ast.Module) -> dict[str, str]:
    prefixes = {}
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Call)
            and call_name(node.value.func) == ROUTER_CALL
        ):
            prefix = const_str(keyword(node.value, "prefix")) or ""
            for target in node.targets:
                if isinstance(target, ast.Name):
                    prefixes[target.id] = prefix
    return prefixes


def routes_of(tree: ast.Module, names: dict[ast.AST, str]) -> list[tuple[str, str, ast.Call, ast.AST]]:
    prefixes = router_prefixes(tree)
    found = []
    for node in names:
        for decorator in getattr(node, "decorator_list", []):
            if not (isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute)):
                continue
            func = decorator.func
            if func.attr not in HTTP_METHODS or not isinstance(func.value, ast.Name):
                continue
            path = const_str(decorator.args[0]) if decorator.args else const_str(keyword(decorator, "path"))
            if path is None:
                continue
            found.append((func.attr.upper(), prefixes.get(func.value.id, "") + path, decorator, node))
    return sorted(found, key=lambda r: (r[1], r[0]))


def api_features(root: Path) -> list[Feature]:
    features = []
    for rel in python_files(root, API_DIR):
        if rel in API_SKIP or Path(rel).name.startswith("_"):
            continue
        tree = parse(root, rel)
        if tree is None:
            continue
        names = qualnames(tree)
        routes = routes_of(tree, names)
        if not routes:
            continue
        table = {f"{method} {path}": [f"{rel}::{names[node]}"] for method, path, _, node in routes}
        features.append(
            Feature(
                name=f"api: {module_name(rel).removeprefix('app.api.')}",
                area="api",
                files=[rel],
                functions=sorted({f"{rel}::{q}" for q in names.values()}),
                entries=sorted({i for ids in table.values() for i in ids}),
                routes=table,
                modules=[module_name(rel)],
                paths=sorted({path for _, path, _, _ in routes}),
            )
        )
    return features


def cli_imports(tree: ast.AST) -> dict[str, str]:
    imported = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or node.level:
            continue
        module = node.module or ""
        if not module.startswith(CLI_DIR.replace("/", ".") + "."):
            continue
        for alias in node.names:
            imported[alias.asname or alias.name] = module.replace(".", "/") + ".py"
    return imported


def cli_registrations(root: Path, files: list[str]) -> list[tuple[str, str, str, bool, str]]:
    registrations = []
    for rel in files:
        tree = parse(root, rel)
        if tree is None:
            continue
        imported = cli_imports(tree)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if (
                isinstance(func, ast.Attribute)
                and func.attr == "add_typer"
                and isinstance(func.value, ast.Name)
                and node.args
                and isinstance(node.args[0], ast.Name)
            ):
                name = const_str(keyword(node, "name"))
                hidden_node = keyword(node, "hidden")
                parent, child = func.value.id, node.args[0].id
            elif (
                isinstance(func, ast.Call)
                and isinstance(func.func, ast.Attribute)
                and func.func.attr == "command"
                and isinstance(func.func.value, ast.Name)
                and func.args
                and node.args
                and isinstance(node.args[0], ast.Name)
            ):
                name = const_str(func.args[0])
                hidden_node = keyword(func, "hidden")
                parent, child = func.func.value.id, node.args[0].id
            else:
                continue
            if name is None:
                continue
            hidden = isinstance(hidden_node, ast.Constant) and hidden_node.value is True
            registrations.append((imported.get(parent, rel), imported.get(child, rel), name, hidden, child))
    return registrations


def cli_prefixes(registrations: list[tuple[str, str, str, bool, str]]) -> dict[str, str]:
    prefixes = {CLI_MAIN: CLI_ROOT}
    for allow_hidden in (False, True):
        changed = True
        while changed:
            changed = False
            for parent, child, name, hidden, _ in registrations:
                if (hidden and not allow_hidden) or child == parent or child in prefixes or parent not in prefixes:
                    continue
                prefixes[child] = f"{prefixes[parent]} {name}"
                changed = True
    return prefixes


def command_target(decorator: ast.AST) -> ast.AST:
    return decorator.func if isinstance(decorator, ast.Call) else decorator


def cli_features(root: Path) -> list[Feature]:
    files = [rel for rel in python_files(root, CLI_DIR) if not Path(rel).name.startswith("_")]
    registrations = cli_registrations(root, [CLI_MAIN, *files])
    prefixes = cli_prefixes(registrations)
    registered: dict[str, set[str]] = {}
    for _, child, _, _, var in registrations:
        registered.setdefault(child, set()).add(var)
    features = []
    for rel in files:
        tree = parse(root, rel)
        if tree is None:
            continue
        names = qualnames(tree)
        command = prefixes.get(rel)
        if command is None:
            continue
        words = command.removeprefix(CLI_ROOT).strip()
        entries = {
            f"{rel}::{q}"
            for node, q in names.items()
            if any(call_name(command_target(d)) in CLI_DECORATORS for d in node.decorator_list)
            or (node in tree.body and q in registered.get(rel, set()))
        }
        features.append(
            Feature(
                name=f"cli: {command}",
                area="cli",
                files=[rel],
                functions=sorted({f"{rel}::{q}" for q in names.values()}),
                entries=sorted(entries),
                modules=[module_name(rel)],
                commands=[words] if words else [],
            )
        )
    return features


def connector_features(root: Path) -> list[Feature]:
    features = []
    base = root / CONNECTORS_DIR
    if not base.is_dir():
        return features
    for package in sorted(p for p in base.iterdir() if (p / "__init__.py").is_file()):
        rels = [
            rel
            for rel in python_files(root, package.relative_to(root).as_posix())
            if "tests" not in rel.split("/")[:-1]
            and not Path(rel).name.startswith("test_")
            and not rel.endswith("conftest.py")
        ]
        functions = set()
        for rel in rels:
            tree = parse(root, rel)
            if tree is not None:
                functions.update(f"{rel}::{q}" for q in qualnames(tree).values())
        features.append(
            Feature(
                name=f"connector: {package.name}",
                area="connector",
                files=rels,
                functions=sorted(functions),
                modules=[f"{CONNECTORS_DIR}.{package.name}"],
            )
        )
    return features


def tool_decorator(node: ast.AST) -> ast.AST | None:
    for decorator in getattr(node, "decorator_list", []):
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if isinstance(target, ast.Name) and target.id == MCP_DECORATOR:
            return decorator
    return None


def mcp_features(root: Path) -> list[Feature]:
    tree = parse(root, MCP_TOOLS_FILE)
    if tree is None:
        return []
    names = qualnames(tree)
    register = next(
        (n for n in tree.body if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef) and n.name == MCP_REGISTER),
        None,
    )
    if register is None:
        return []
    features = []
    for node in ast.walk(register):
        if node is register or not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        decorator = tool_decorator(node)
        if decorator is None:
            continue
        exposed = const_str(keyword(decorator, "name")) if isinstance(decorator, ast.Call) else None
        tool = exposed or node.name
        features.append(
            Feature(
                name=f"mcp: {tool}",
                area="mcp",
                files=[MCP_TOOLS_FILE],
                functions=ids_within(MCP_TOOLS_FILE, node, names),
                words=[tool],
            )
        )
    return sorted(features, key=lambda f: f.name)


def spa_route_path(rel: str) -> str | None:
    if not rel.endswith(SPA_ROUTE_SUFFIXES) or rel.endswith(WEB_TEST_SUFFIXES) or Path(rel).name.startswith("__"):
        return None
    stem = rel.rsplit(".", 1)[0]
    parts = []
    for segment in re.split(r"[/.]", stem):
        if segment == "index" or segment.startswith(("_", "(", "-")):
            continue
        segment = segment.rstrip("_")
        parts.append("{}" if segment.startswith("$") else segment)
    return "/" + "/".join(parts)


def spa_route_files(root: Path) -> dict[str, list[str]]:
    base = root / SPA_ROUTES_DIR
    files: dict[str, list[str]] = {}
    if not base.is_dir():
        return files
    for path in sorted(base.rglob("*")):
        route = spa_route_path(path.relative_to(base).as_posix()) if path.is_file() else None
        if route is not None:
            files.setdefault(route, []).append(path.relative_to(root).as_posix())
    return files


def page_features(root: Path) -> list[Feature]:
    features: dict[str, Feature] = {}
    tree = parse(root, WEB_ROUTER_FILE)
    if tree is not None:
        names = qualnames(tree)
        for method, path, decorator, node in routes_of(tree, names):
            response = keyword(decorator, "response_class")
            if method != "GET" or not (isinstance(response, ast.Name) and response.id == HTML_RESPONSE):
                continue
            features.setdefault(
                path,
                Feature(
                    name=f"page: {path}",
                    area="page",
                    files=[WEB_ROUTER_FILE],
                    functions=ids_within(WEB_ROUTER_FILE, node, names),
                    paths=[path],
                ),
            )
    for fragment in sorted((root / SPA_PAGES_DIR).glob("*.json")):
        data = json.loads(fragment.read_text(encoding="utf-8"))
        path = data.get("path") if isinstance(data, dict) else None
        rel = fragment.relative_to(root).as_posix()
        if isinstance(path, str) and path in features:
            features[path].files.append(rel)
            continue
        if not isinstance(path, str) or not isinstance(data.get(SPA_ROUTE_KEY), dict):
            continue
        features[path] = Feature(
            name=f"page: {path}", area="page", files=[rel], functions=[], paths=[path], traceable=False
        )
    route_files = spa_route_files(root)
    for path, feature in features.items():
        key = SPA_SPLAT.sub("{}", PATH_PARAM.sub("{}", path)).rstrip("/") or "/"
        feature.files.extend(route_files.get(key, []))
    return sorted(features.values(), key=lambda f: f.name)


def handler_imports(handler: ast.AST) -> list[tuple[str, str]]:
    found = []
    for node in ast.walk(handler):
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith(WORKER_IMPL_PREFIX):
            found.extend((node.module.replace(".", "/") + ".py", alias.name) for alias in node.names)
    return found


def job_features(root: Path) -> list[Feature]:
    base = root / WORKER_DIR
    if not base.is_dir():
        return []
    features = []
    for path in sorted(base.glob(WORKER_GLOB)):
        rel = path.relative_to(root).as_posix()
        tree = parse(root, rel)
        if tree is None:
            continue
        names = qualnames(tree)
        top = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)}
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and call_name(node.func) == JOB_KIND_CALL):
                continue
            kind = const_str(keyword(node, "name"))
            handler = keyword(node, "handler")
            if kind is None:
                continue
            functions: set[str] = set()
            idents: set[str] = set()
            files = {rel}
            if isinstance(handler, ast.Name) and handler.id in top:
                functions.update(ids_within(rel, top[handler.id], names))
                idents.add(handler.id)
                for impl_rel, impl_name in handler_imports(top[handler.id]):
                    impl_tree = parse(root, impl_rel)
                    if impl_tree is None:
                        continue
                    impl_names = qualnames(impl_tree)
                    impl = next((n for n in impl_tree.body if getattr(n, "name", None) == impl_name), None)
                    if isinstance(impl, ast.FunctionDef | ast.AsyncFunctionDef):
                        functions.update(ids_within(impl_rel, impl, impl_names))
                        idents.add(impl_name)
                        files.add(impl_rel)
            features.append(
                Feature(
                    name=f"job: {kind}",
                    area="job",
                    files=sorted(files),
                    functions=sorted(functions),
                    words=[kind],
                    idents=sorted(idents),
                )
            )
    return sorted(features, key=lambda f: f.name)


def build_registry(root: Path) -> list[Feature]:
    return [
        *api_features(root),
        *cli_features(root),
        *connector_features(root),
        *mcp_features(root),
        *page_features(root),
        *job_features(root),
    ]


def path_segments(raw: str) -> tuple[str, ...] | None:
    text = URL_HOST.sub("", raw.strip()).split("?", 1)[0].split("#", 1)[0]
    if not text.startswith("/") or " " in text:
        return None
    text = PATH_PARAM.sub("{}", text)
    segments = tuple("{}" if s.startswith((":", "$")) else s for s in text.strip("/").split("/"))
    return segments if segments != ("",) else ()


def route_pattern(path: str) -> tuple[tuple[str, ...], bool]:
    tail = bool(re.search(r"\{[^}]*:path\}$", path))
    return path_segments(path) or (), tail


def path_matches(pattern: tuple[str, ...], tail: bool, literal: tuple[str, ...]) -> bool:
    if tail:
        if len(literal) < len(pattern):
            return False
        literal = literal[: len(pattern)]
    elif len(literal) != len(pattern):
        return False
    return all(p == "{}" or s == "{}" or p == s for p, s in zip(pattern, literal, strict=True))


def is_test_file(rel: str) -> bool:
    parts = rel.split("/")
    if parts[0] == "web":
        return rel.endswith(WEB_TEST_SUFFIXES)
    return rel.endswith(".py") and (parts[0] == "tests" or (parts[0] == "connectors" and "tests" in parts[:-1]))


def test_files(root: Path) -> list[str]:
    found = []
    for top in TEST_TOPS:
        for dirpath, dirnames, filenames in os.walk(root / top):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            for name in sorted(filenames):
                rel = (Path(dirpath) / name).relative_to(root).as_posix()
                if is_test_file(rel):
                    found.append(rel)
    return found


def file_terms(text: str) -> dict[str, set[Any]]:
    modules: set[str] = set()
    refs = [m.replace("/", ".") for m in MODULE_REF.findall(text)]
    for module, names in FROM_IMPORT.findall(text):
        refs.extend(f"{module}.{name}" for name in re.split(r"[\s,]+", names) if name)
    for ref in refs:
        parts = ref.split(".")
        modules.update(".".join(parts[:i]) for i in range(2, len(parts) + 1))
    literals = {s for pattern in STRING_LITERALS for s in pattern.findall(text)}
    paths = {segs for s in literals if (segs := path_segments(s)) is not None}
    commands: set[str] = set()
    if any(marker in text for marker in CLI_INVOKE_MARKERS):
        for first, second in INVOKE_HEAD.findall(text):
            commands.add(first)
            if second:
                commands.add(f"{first} {second}")
    for literal in literals:
        words = literal.split()
        if len(words) > 1 and words[0] == CLI_ROOT:
            commands.update(" ".join(words[1:i]) for i in range(2, len(words) + 1))
    return {"modules": modules, "literals": literals, "paths": paths, "commands": commands}


def index_by(features: list[Feature], attribute: str, area: str | None = None) -> dict[str, list[str]]:
    index: dict[str, list[str]] = {}
    for feature in features:
        if area is None or feature.area == area:
            for term in getattr(feature, attribute):
                index.setdefault(term, []).append(feature.name)
    return index


def path_index(features: list[Feature]) -> dict[str, Any]:
    exact: dict[tuple[str, ...], list[str]] = {}
    keyed: dict[tuple[int, str], list[PathEntry]] = {}
    tails: list[PathEntry] = []
    for feature in features:
        for path in feature.paths:
            pattern, tail = route_pattern(path)
            if tail:
                tails.append((pattern, tail, feature.name))
            elif "{}" not in pattern:
                exact.setdefault(pattern, []).append(feature.name)
            else:
                keyed.setdefault((len(pattern), pattern[0]), []).append((pattern, tail, feature.name))
    return {"exact": exact, "keyed": keyed, "tails": tails}


def path_hits(index: dict[str, Any], paths: set[tuple[str, ...]]) -> set[str]:
    hits: set[str] = set()
    keyed = index["keyed"]
    for literal in paths:
        if "{}" not in literal:
            hits.update(index["exact"].get(literal, []))
            candidates = [
                *keyed.get((len(literal), literal[0] if literal else ""), []),
                *keyed.get((len(literal), "{}"), []),
            ]
        else:
            candidates = [
                *(
                    (pattern, False, name)
                    for pattern, names in index["exact"].items()
                    if len(pattern) == len(literal)
                    for name in names
                ),
                *(entry for (size, _), entries in keyed.items() if size == len(literal) for entry in entries),
            ]
        for pattern, tail, name in [*candidates, *index["tails"]]:
            if name not in hits and path_matches(pattern, tail, literal):
                hits.add(name)
    return hits


def file_hits(rel: str, text: str, indexes: dict[str, Any]) -> set[str]:
    terms = file_terms(text)
    hits: set[str] = set()
    for key in ("modules", "commands"):
        for term in terms[key] & indexes[key].keys():
            hits.update(indexes[key][term])
    for ident, names in indexes["idents"].items():
        if ident in text:
            hits.update(names)
    for term in terms["literals"] & indexes["jobs"].keys():
        hits.update(indexes["jobs"][term])
    if MCP_MARKER in text.lower():
        for term in terms["literals"] & indexes["tools"].keys():
            hits.update(indexes["tools"][term])
    hits.update(path_hits(indexes["paths"], terms["paths"]))
    for prefix, names in indexes["dirs"].items():
        if rel.startswith(prefix):
            hits.update(names)
    return hits


def proxy_evidence(root: Path, features: list[Feature]) -> dict[str, list[str]]:
    indexes: dict[str, Any] = {
        "modules": index_by(features, "modules"),
        "commands": index_by(features, "commands"),
        "idents": index_by(features, "idents"),
        "jobs": index_by(features, "words", "job"),
        "tools": index_by(features, "words", "mcp"),
        "paths": path_index(features),
        "dirs": {f"{m.replace('.', '/')}/": [f.name] for f in features if f.area == "connector" for m in f.modules},
    }
    evidence: dict[str, list[str]] = {f.name: [] for f in features}
    for rel in test_files(root):
        try:
            text = (root / rel).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        hits = file_hits(rel, text, indexes)
        if len(hits) > PROXY_SWEEP_LIMIT:
            continue
        for name in hits:
            evidence[name].append(rel)
    return evidence


def precise_result(feature: Feature, traced: set[str]) -> dict[str, Any]:
    ran = [f for f in feature.functions if f in traced]
    entries = feature.entries or feature.functions
    result: dict[str, Any] = {
        "covered": any(e in traced for e in entries),
        "method": "precise",
        "functions_ran": len(ran),
        "functions_total": len(feature.functions),
    }
    if feature.entries:
        result["entries_ran"] = sum(1 for e in feature.entries if e in traced)
        result["entries_total"] = len(feature.entries)
    if feature.routes:
        result["routes_ran"] = sum(1 for ids in feature.routes.values() if any(i in traced for i in ids))
        result["routes_total"] = len(feature.routes)
    return result


def evaluate(
    root: Path,
    features: list[Feature],
    traced: set[str] | None,
    universe: list[Feature] | None = None,
    with_tests: bool = False,
) -> list[dict[str, Any]]:
    needs_proxy = with_tests or any(traced is None or not f.traceable for f in features)
    evidence = proxy_evidence(root, universe or features) if needs_proxy else {}
    results = []
    for feature in features:
        if traced is not None and feature.traceable:
            result = precise_result(feature, traced)
            if with_tests:
                result["tests"] = evidence[feature.name]
        else:
            tests = evidence[feature.name]
            result = {"covered": bool(tests), "method": "proxy", "tests": tests}
        results.append({"name": feature.name, "area": feature.area, "files": feature.files, **result})
    return results


def summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    areas = {}
    for area in AREAS:
        rows = [r for r in results if r["area"] == area]
        if rows:
            covered = sum(1 for r in rows if r["covered"])
            areas[area] = {"features": len(rows), "covered": covered, "share": round(covered / len(rows), 4)}
    covered = sum(1 for r in results if r["covered"])
    return {
        "features": len(results),
        "covered": covered,
        "share": round(covered / len(results), 4) if results else None,
        "areas": areas,
    }


def load_traces(directory: Path) -> tuple[set[str], int]:
    functions: set[str] = set()
    count = 0
    for path in sorted(directory.rglob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        functions.update(data.get("functions", []))
        count += 1
    return functions, count


def git_head(root: Path) -> str | None:
    result = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def coverage_report(
    root: Path, traced: set[str] | None, *, traces: int | None = None, expected: int | None = None
) -> dict[str, Any]:
    results = evaluate(root, build_registry(root), traced)
    return {
        "schema": SCHEMA_VERSION,
        "method": "proxy" if traced is None else "precise",
        "commit": os.environ.get("GITHUB_SHA") or git_head(root),
        "run_id": os.environ.get("GITHUB_RUN_ID"),
        "created_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "traces": traces,
        "expected_traces": expected,
        "summary": summarize(results),
        "features": results,
        "functions": sorted(traced) if traced is not None else [],
    }


def pct(share: float | None) -> str:
    if share is None:
        return "n/a"
    value = round(share * 100, 1)
    return f"{int(value) if value.is_integer() else value}%"


def uncovered_by_area(results: list[dict[str, Any]]) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = {}
    for row in results:
        if not row["covered"]:
            grouped.setdefault(row["area"], []).append(row["name"])
    return {area: sorted(grouped[area]) for area in AREAS if area in grouped}


def render_summary(report: dict[str, Any]) -> str:
    summary = report["summary"]
    lines = ["## Feature coverage", ""]
    if report["method"] == "precise":
        lines.append(
            "Product functions that ran during the full suite (`scripts/dev/feature_trace.py`), "
            f"mapped to features derived from the code. {SPA_NOTE}."
        )
    else:
        lines.append(f"Static proxy: {PROXY_RULE}.")
    if report.get("expected_traces") and (report.get("traces") or 0) < report["expected_traces"]:
        lines += ["", f"Partial: {report.get('traces') or 0} of {report['expected_traces']} shard traces were found."]
    lines += [
        "",
        f"**{summary['covered']} of {summary['features']} features covered ({pct(summary['share'])}).**",
        "",
        "| Area | Features | Covered | Share |",
        "| --- | --- | --- | --- |",
    ]
    for area, row in summary["areas"].items():
        lines.append(f"| {area} | {row['features']} | {row['covered']} | {pct(row['share'])} |")
    grouped = uncovered_by_area(report["features"])
    if grouped:
        lines += ["", "### Uncovered features", ""]
        for area, names in grouped.items():
            lines += [f"<details><summary>{area} ({len(names)})</summary>", ""]
            lines += [f"- `{name}`" for name in names]
            lines += ["", "</details>", ""]
    return "\n".join(lines).rstrip() + "\n"


def run_gh(root: Path, *args: str) -> str:
    if shutil.which("gh") is None:
        raise CoverageUnavailable("`gh` is not installed")
    result = subprocess.run(["gh", *args], cwd=root, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise CoverageUnavailable(f"gh {args[0]} failed: {result.stderr.strip() or result.returncode}")
    return result.stdout


def list_artifacts(root: Path, page: int) -> list[dict[str, Any]]:
    out = run_gh(
        root,
        "api",
        f"repos/{{owner}}/{{repo}}/actions/artifacts?name={ARTIFACT_NAME}&per_page={ARTIFACT_PAGE_SIZE}&page={page}",
        "--jq",
        ".artifacts[] | [.id, .workflow_run.id, .created_at, .workflow_run.head_sha, .expired] | @tsv",
    )
    rows = []
    for line in out.splitlines():
        artifact_id, run_id, created_at, head_sha, expired = line.split("\t")
        rows.append(
            {
                "id": int(artifact_id),
                "run_id": int(run_id),
                "created_at": created_at,
                "head_sha": head_sha,
                "expired": expired == "true",
            }
        )
    return sorted(rows, key=lambda r: r["created_at"], reverse=True)


def landed(root: Path, sha: str) -> bool:
    try:
        status = run_gh(root, "api", f"repos/{{owner}}/{{repo}}/compare/{ARTIFACT_BRANCH}...{sha}", "--jq", ".status")
    except CoverageUnavailable as exc:
        if any(code in str(exc) for code in MISSING_COMMIT_ERRORS):
            return False
        raise
    return status.strip() in LANDED_STATUSES


def download_artifact(root: Path, run_id: int) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        run_gh(root, "run", "download", str(run_id), "--name", ARTIFACT_NAME, "--dir", tmp)
        path = Path(tmp) / ARTIFACT_FILE
        if not path.is_file():
            raise CoverageUnavailable(f"run {run_id}'s {ARTIFACT_NAME} artifact holds no {ARTIFACT_FILE}")
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise CoverageUnavailable(f"run {run_id}'s {ARTIFACT_FILE} is not JSON: {exc}") from exc


def fetch_artifact(root: Path, before: str | None = None) -> dict[str, Any]:
    page = 1
    while rows := list_artifacts(root, page):
        for row in rows:
            if row["expired"] or (before is not None and row["created_at"] > before):
                continue
            if landed(root, row["head_sha"]):
                data = download_artifact(root, row["run_id"])
                data.setdefault("run_id", row["run_id"])
                return data
        page += 1
    raise CoverageUnavailable(
        f"no unexpired `{ARTIFACT_NAME}` artifact of a commit on {ARTIFACT_BRANCH}"
        + (f" created before {before}" if before else "")
    )


def resolve_query(features: list[Feature], query: str, root: Path) -> list[Feature]:
    exact = [f for f in features if f.name == query]
    if exact:
        return exact
    candidate = Path(query)
    if candidate.is_absolute():
        try:
            candidate = candidate.resolve().relative_to(root.resolve())
        except ValueError:
            return []
    rel = candidate.as_posix().strip("/")
    by_path = [f for f in features if any(file == rel or file.startswith(f"{rel}/") for file in f.files)]
    if by_path:
        return by_path
    lowered = query.lower()
    return [f for f in features if lowered in f.name.lower()]


def source_line(report: dict[str, Any] | None, note: str | None) -> str:
    if report is not None:
        commit = (report.get("commit") or "")[:10] or "unknown commit"
        return f"source: CI run {report.get('run_id')} on {commit}, landed on {ARTIFACT_BRANCH} ({report.get('created_at')})"
    return f"source: static proxy ({PROXY_RULE}); no coverage artifact: {note}"


def describe(row: dict[str, Any]) -> str:
    state = "covered" if row["covered"] else "not covered"
    if row["method"] == "precise":
        detail = f"{row['functions_ran']} of {row['functions_total']} functions ran"
        if "routes_total" in row:
            detail += f", {row['routes_ran']} of {row['routes_total']} routes"
        elif "entries_total" in row:
            detail += f", {row['entries_ran']} of {row['entries_total']} commands"
        tests = row.get("tests") or []
        if tests:
            detail += f"; tests naming it (proxy): {', '.join(tests[:EVIDENCE_SHOWN])}"
            detail += f" +{len(tests) - EVIDENCE_SHOWN} more" if len(tests) > EVIDENCE_SHOWN else ""
        return f"{state} (precise: {detail})"
    tests = row["tests"]
    if not tests:
        return f"{state} (proxy: no test file names it)"
    shown = ", ".join(tests[:EVIDENCE_SHOWN])
    more = f" +{len(tests) - EVIDENCE_SHOWN} more" if len(tests) > EVIDENCE_SHOWN else ""
    return f"{state} (proxy: {shown}{more})"


def answer(
    root: Path, queries: list[str], uncovered: bool, use_artifact: bool
) -> tuple[list[str], list[dict[str, Any]]]:
    report = None
    note = "--proxy was given"
    if use_artifact:
        try:
            report = fetch_artifact(root)
        except CoverageUnavailable as exc:
            note = str(exc)
    traced = set(report.get("functions", [])) if report is not None else None
    features = build_registry(root)
    lines = [source_line(report, note)]
    if queries:
        selected: list[Feature] = []
        for query in queries:
            matched = resolve_query(features, query, root)
            if not matched:
                lines.append(f"{query}: no feature matches; try a path under app/, cli/ or connectors/, or a name")
            selected.extend(f for f in matched if f not in selected)
        results = evaluate(root, selected, traced, features, with_tests=True)
        for row in results:
            lines += [row["name"], f"  {describe(row)}", f"  {ADVICE_COVERED if row['covered'] else ADVICE_UNCOVERED}"]
        return lines, results
    results = evaluate(root, features, traced)
    summary = summarize(results)
    lines.append(f"{summary['covered']} of {summary['features']} features covered ({pct(summary['share'])})")
    if uncovered:
        for area, names in uncovered_by_area(results).items():
            lines.append(f"{area} ({len(names)} uncovered of {summary['areas'][area]['features']}):")
            lines += [f"  {name}" for name in names]
        lines.append(ADVICE_UNCOVERED)
    else:
        for area, row in summary["areas"].items():
            lines.append(f"  {area}: {row['covered']} of {row['features']} ({pct(row['share'])})")
    return lines, results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Feature coverage: features are derived from the code (API router modules, CLI command groups, "
            "connector packages, MCP foundation tools, pages, worker job kinds). A feature is covered when the "
            "full suite ran at least one of its product functions (precise, from the latest "
            f"`{ARTIFACT_NAME}` artifact of a commit on {ARTIFACT_BRANCH}, via gh) or, without that artifact, when {PROXY_RULE} (proxy)."
        )
    )
    parser.add_argument("--feature", action="append", default=[], help="a feature name, part of one, or a path")
    parser.add_argument("--uncovered", action="store_true", help="list the uncovered features by area")
    parser.add_argument("--proxy", action="store_true", help="skip the coverage artifact and use the static proxy")
    parser.add_argument("--from-traces", type=Path, help="CI: compute precise coverage from feature_trace JSON files")
    parser.add_argument("--expected-traces", type=int, help="CI: how many shard traces --from-traces should hold")
    parser.add_argument("--write-json", type=Path, help="CI: write the full coverage report here")
    parser.add_argument("--summary", type=Path, help="CI: append the markdown summary to this file")
    parser.add_argument("--json", action="store_true", help="print the per-feature results as JSON")
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[2], help="repository root")
    args = parser.parse_args(argv)
    root = args.repo.resolve()
    if args.from_traces or args.write_json or args.summary:
        traced = None
        traces = None
        if args.from_traces:
            traced, traces = load_traces(args.from_traces)
        report = coverage_report(root, traced, traces=traces, expected=args.expected_traces)
        if args.write_json:
            args.write_json.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
        markdown = render_summary(report)
        if args.summary:
            with args.summary.open("a", encoding="utf-8") as handle:
                handle.write(markdown)
        else:
            print(markdown, end="")
        return 0
    lines, results = answer(root, args.feature, args.uncovered, not args.proxy)
    if args.json:
        print(json.dumps({"source": lines[0], "features": results}, indent=1))
    else:
        print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
