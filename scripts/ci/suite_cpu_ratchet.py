#!/usr/bin/env python3
from __future__ import annotations

import argparse
import ast
import json
import math
import re
import subprocess
import sys
from collections import defaultdict

BUDGET_SECONDS = 5.0
UNRECORDED_TEST_SECONDS = 0.5
UNKNOWN_PARAMETRIZE_WIDTH = 3
DURATIONS = ".test_durations"
EXCEPTIONS = "tests/suite_cpu_exceptions.json"
EXCEPTION_NAMES = (
    "new_feature",
    "bug",
    "security",
    "non_obvious_logic",
    "frozen_pair_contract",
    "whole_surface_sweep",
)
TEST_FILE = re.compile(r"^(tests|connectors)/(?:[A-Za-z0-9_.-]+/)*(test_[A-Za-z0-9_]+|[A-Za-z0-9_]+_test)\.py$")
SHA = re.compile(r"^[0-9a-f]{7,40}$")


class UnreadableBlobError(RuntimeError):
    pass


def git(*args: str) -> str:
    result = subprocess.run(["git", *args], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def parametrize_width(decorator: ast.expr) -> int:
    if not isinstance(decorator, ast.Call):
        return 1
    func = decorator.func
    if not (isinstance(func, ast.Attribute) and func.attr == "parametrize") or len(decorator.args) < 2:
        return 1
    values = decorator.args[1]
    if isinstance(values, (ast.List, ast.Tuple, ast.Set)):
        return max(1, len(values.elts))
    return UNKNOWN_PARAMETRIZE_WIDTH


def defined_tests(source: str) -> dict[str, int]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}
    found: dict[str, int] = {}

    def visit(body: list[ast.stmt], prefix: str, inherited: int) -> None:
        for node in body:
            if isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                width = inherited
                for decorator in node.decorator_list:
                    width *= parametrize_width(decorator)
                visit(node.body, f"{prefix}{node.name}::", width)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
                width = inherited
                for decorator in node.decorator_list:
                    width *= parametrize_width(decorator)
                found[f"{prefix}{node.name}"] = width

    visit(tree.body, "", 1)
    return found


def recorded_seconds(durations: dict[str, float]) -> dict[str, tuple[float, int]]:
    seconds: dict[str, float] = defaultdict(float)
    cases: dict[str, int] = defaultdict(int)
    for node_id, recorded in durations.items():
        function_id = node_id.split("[", 1)[0]
        seconds[function_id] += recorded
        cases[function_id] += 1
    return {function_id: (seconds[function_id], cases[function_id]) for function_id in seconds}


def file_cost(path: str, source: str, totals: dict[str, tuple[float, int]]) -> float:
    cost = 0.0
    for name, width in defined_tests(source).items():
        seconds, cases = totals.get(f"{path}::{name}", (0.0, 0))
        cost += seconds + max(0, width - cases) * UNRECORDED_TEST_SECONDS
    return cost


def load_durations(*refs: str) -> dict[str, tuple[float, int]]:
    merged: dict[str, float] = {}
    for ref in refs:
        text = show(ref, DURATIONS)
        merged.update(json.loads(text) if text else {})
    return recorded_seconds(merged)


def show(ref: str, path: str) -> str:
    if not git("ls-tree", "--name-only", ref, "--", path).strip():
        return ""
    try:
        return git("show", f"{ref}:{path}")
    except RuntimeError as error:
        raise UnreadableBlobError(
            f"{path} exists at {ref} but its contents could not be read, so its cost cannot be compared. "
            f"The checkout must hold or be able to fetch that blob (a blob:none partial clone needs its "
            f"credentials to fetch it). {error}"
        ) from error


def changed_test_files(base: str, head: str) -> list[str]:
    merge_base = git("merge-base", base, head).strip()
    names = git("diff", "--no-renames", "--name-only", merge_base, head, "--").splitlines()
    return [name for name in names if TEST_FILE.match(name)]


def growth(base: str, head: str) -> tuple[dict[str, float], str]:
    merge_base = git("merge-base", base, head).strip()
    timings = load_durations(merge_base, head)
    per_file: dict[str, float] = {}
    for path in changed_test_files(base, head):
        delta = file_cost(path, show(head, path), timings) - file_cost(path, show(merge_base, path), timings)
        if delta:
            per_file[path] = delta
    return per_file, merge_base


def declared_exceptions(head: str) -> dict[str, str]:
    text = show(head, EXCEPTIONS)
    return {path: name for path, name in json.loads(text).items()} if text else {}


def evaluate(per_file: dict[str, float], exceptions: dict[str, str]) -> tuple[float, float, list[str]]:
    problems = [
        f"{path} is listed in {EXCEPTIONS} with '{name}', which is not one of: {', '.join(EXCEPTION_NAMES)}"
        for path, name in sorted(exceptions.items())
        if name not in EXCEPTION_NAMES
    ]
    excused = sum(delta for path, delta in per_file.items() if exceptions.get(path) in EXCEPTION_NAMES)
    counted = sum(per_file.values()) - excused
    return counted, excused, problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Refuse a pull request that grows the suite's CPU past its budget.")
    parser.add_argument("base")
    parser.add_argument("head")
    parser.add_argument("--budget", type=float, default=BUDGET_SECONDS)
    args = parser.parse_args(argv)
    for sha in (args.base, args.head):
        if not SHA.match(sha):
            print(f"{sha!r} does not look like a git SHA", file=sys.stderr)
            return 2
    try:
        per_file, merge_base = growth(args.base, args.head)
        exceptions = declared_exceptions(args.head)
    except RuntimeError as error:
        print(f"::error title=Suite CPU budget::{' '.join(str(error).split())}")
        return 2
    counted, excused, problems = evaluate(per_file, exceptions)
    print(f"suite CPU growth against {merge_base[:10]}: {sum(per_file.values()):+.1f}s recorded-or-estimated")
    for path, delta in sorted(per_file.items(), key=lambda item: -item[1]):
        mark = f" (exception: {exceptions[path]})" if exceptions.get(path) in EXCEPTION_NAMES else ""
        print(f"  {delta:+8.1f}s  {path}{mark}")
    for problem in problems:
        print(f"::error::{problem}")
    if problems:
        return 1
    if counted > args.budget:
        names = ", ".join(sorted(path for path, delta in per_file.items() if path not in exceptions and delta > 0))
        print(
            f"::error title=Suite CPU budget::this change adds {counted:.1f}s of test CPU, over the "
            f"{args.budget:.0f}s budget ({math.ceil(counted / UNRECORDED_TEST_SECONDS)} unrecorded tests' worth). "
            f"Trim it, or name the CLAUDE.md exception ({', '.join(EXCEPTION_NAMES)}) for the file in {EXCEPTIONS}: {names}"
        )
        return 1
    print(f"within the {args.budget:.0f}s budget ({counted:.1f}s counted, {excused:.1f}s under a named exception)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
