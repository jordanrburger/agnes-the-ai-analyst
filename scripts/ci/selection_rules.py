from __future__ import annotations

import ast
import json
import re
import tomllib
from collections.abc import Iterable
from functools import cache
from pathlib import Path

RULES_FILE = Path(__file__).resolve().parent / "selection_rules.json"
ROUTE_VERBS = frozenset({"get", "post", "put", "patch", "delete", "head", "options", "websocket", "api_route"})
MIN_ROUTE_TOKEN = 10
ROUTE_PARAMETER = "[^/\"' ]+"
MAX_ROUTE_TOKENS_PER_FILE = 12
ROUTER_TREE = "app/api/"


@cache
def load_rules() -> dict:
    return json.loads(RULES_FILE.read_text(encoding="utf-8"))


@cache
def glob_pattern(glob: str) -> re.Pattern[str]:
    out = []
    index = 0
    while index < len(glob):
        if glob.startswith("**/", index):
            out.append("(?:.*/)?")
            index += 3
        elif glob.startswith("**", index):
            out.append(".*")
            index += 2
        elif glob[index] == "*":
            out.append("[^/]*")
            index += 1
        elif glob[index] == "?":
            out.append("[^/]")
            index += 1
        else:
            out.append(re.escape(glob[index]))
            index += 1
    return re.compile("".join(out) + r"\Z")


def matches_any(path: str, globs: Iterable[str]) -> bool:
    return any(glob_pattern(glob).match(path) for glob in globs)


def is_full_trigger(path: str) -> bool:
    return matches_any(path, load_rules()["full_triggers"])


def inert_file(path: str) -> bool:
    return path in load_rules()["inert_files"]


def section_triggers_full(path: str, base: str | None, head: str | None) -> bool | None:
    sections = load_rules()["full_trigger_sections"].get(path)
    if sections is None:
        return None
    if base is None or head is None:
        return True
    try:
        before, after = tomllib.loads(base), tomllib.loads(head)
    except tomllib.TOMLDecodeError:
        return True
    return any(_section(before, name) != _section(after, name) for name in sections)


def _section(document: dict, dotted: str) -> object:
    node: object = document
    for key in dotted.split("."):
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    return node


def rule_tests(available: Iterable[str], changed: Iterable[str]) -> dict[str, set[str]]:
    changed = list(changed)
    available = list(available)
    selected: dict[str, set[str]] = {}
    for rule in load_rules()["rules"]:
        if not any(matches_any(path, rule["paths"]) for path in changed):
            continue
        tests = {test for glob in rule["tests"] for test in available if glob_pattern(glob).match(test)}
        selected[rule["name"]] = tests
    return selected


def route_patterns(
    path: str,
    source: str | None,
    changed_lines: set[int] | None = None,
    old_source: str | None = None,
    old_changed_lines: set[int] | None = None,
) -> list[str]:
    if not (path.startswith(ROUTER_TREE) and path.endswith(".py")):
        return []
    patterns, changed = _scan_routes(source, changed_lines)
    _, old_changed = _scan_routes(old_source, old_changed_lines)
    every = sorted(patterns) if len(patterns) <= MAX_ROUTE_TOKENS_PER_FILE else []
    return sorted(set(every) | changed | old_changed)


def _scan_routes(source: str | None, changed_lines: set[int] | None) -> tuple[set[str], set[str]]:
    if source is None:
        return set(), set()
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return set(), set()
    prefixes: dict[str, str] = {}
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Call)
            and getattr(node.value.func, "id", None) == "APIRouter"
        ):
            prefix = next(
                (
                    keyword.value.value
                    for keyword in node.value.keywords
                    if keyword.arg == "prefix"
                    and isinstance(keyword.value, ast.Constant)
                    and isinstance(keyword.value.value, str)
                ),
                "",
            )
            for target in node.targets:
                if isinstance(target, ast.Name):
                    prefixes[target.id] = prefix
    patterns: set[str] = set()
    changed: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        first = min([node.lineno, *(d.lineno for d in node.decorator_list)])
        touched = bool(changed_lines) and any(first <= n <= (node.end_lineno or node.lineno) for n in changed_lines)
        for decorator in node.decorator_list:
            if not (
                isinstance(decorator, ast.Call)
                and isinstance(decorator.func, ast.Attribute)
                and decorator.func.attr in ROUTE_VERBS
                and isinstance(decorator.func.value, ast.Name)
                and decorator.args
                and isinstance(decorator.args[0], ast.Constant)
                and isinstance(decorator.args[0].value, str)
            ):
                continue
            full = prefixes.get(decorator.func.value.id, "") + decorator.args[0].value
            pieces = re.split(r"\{[^}]*\}", full)
            if pieces[-1] == "/":
                pieces[-1] = ""
            static = "".join(pieces)
            if len(static) >= MIN_ROUTE_TOKEN and static.count("/") >= 2:
                pattern = ROUTE_PARAMETER.join(re.sub(r"([.\[\]()*+?{}|^$\\])", r"\\\1", piece) for piece in pieces)
                patterns.add(pattern)
                if touched:
                    changed.add(pattern)
    return patterns, changed
