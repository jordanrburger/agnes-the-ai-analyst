#!/usr/bin/env python3
from __future__ import annotations

import argparse
import ast
import gzip
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from scripts.ci.selection_rules import load_rules

MAP_VERSION = 1
MODULE_SCOPE = "<module>"
CLASS_BODY = "<class>"


def test_id(context: str) -> str:
    return context.split("|", 1)[0].split("[", 1)[0]


def context_phase(context: str) -> str:
    return context.partition("|")[2]


def drop_hub_scopes(files: dict[str, dict[str, list[int]]], tests: list[str], share: float) -> int:
    file_of = [test.split("::", 1)[0] for test in tests]
    limit = share * len(set(file_of))
    dropped = 0
    for scopes in files.values():
        for scope, ids in scopes.items():
            if ids and len({file_of[i] for i in ids}) > limit:
                scopes[scope] = []
                dropped += 1
    return dropped


def scope_table(source: str) -> list[str] | None:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    table = [MODULE_SCOPE] * (source.count("\n") + 2)

    def claim(node: ast.AST, name: str) -> None:
        decorators = getattr(node, "decorator_list", [])
        start = min([node.lineno, *(d.lineno for d in decorators)])
        for line in range(start, (node.end_lineno or node.lineno) + 1):
            if line < len(table):
                table[line] = name

    def visit(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                claim(child, f"{prefix}{child.name}.{CLASS_BODY}")
                visit(child, f"{prefix}{child.name}.")
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                claim(child, prefix + child.name)
            else:
                visit(child, prefix)

    visit(tree, "")
    return table


def is_body_scope(scope: str) -> bool:
    return scope == MODULE_SCOPE or scope.endswith("." + CLASS_BODY)


def relative_path(measured: str, prefixes: list[str]) -> str | None:
    for prefix in prefixes:
        if measured.startswith(prefix):
            return measured[len(prefix) :]
    return None if Path(measured).is_absolute() else measured


def build(data_file: Path, root: Path, prefixes: list[str], commit: str) -> dict:
    import coverage

    data = coverage.CoverageData(str(data_file))
    data.read()
    map_filter = load_rules()["map_filter"]
    skipped_phases = set(map_filter["drop_phases"])
    index: dict[str, int] = {}
    files: dict[str, dict[str, list[int]]] = {}
    for measured in sorted(data.measured_files()):
        rel = relative_path(measured, prefixes)
        if rel is None:
            continue
        try:
            table = scope_table((root / rel).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue
        if table is None:
            continue
        scopes: dict[str, set[int]] = {scope: set() for scope in table}
        for line, contexts in data.contexts_by_lineno(measured).items():
            scope = table[line] if line < len(table) else MODULE_SCOPE
            scopes.setdefault(scope, set())
            for context in contexts:
                test = test_id(context)
                if not test:
                    continue
                position = index.setdefault(test, len(index))
                if context_phase(context) not in skipped_phases:
                    scopes[scope].add(position)
        files[rel] = {scope: sorted(tests) for scope, tests in sorted(scopes.items())}
    tests = list(index)
    hubs = drop_hub_scopes(files, tests, map_filter["hub_test_file_share"])
    return {
        "version": MAP_VERSION,
        "commit": commit,
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
        "hub_scopes_dropped": hubs,
        "tests": tests,
        "files": files,
    }


def write_map(coverage_map: dict, out: Path) -> None:
    payload = json.dumps(coverage_map, separators=(",", ":")).encode()
    with gzip.open(out, "wb", compresslevel=9) as handle:
        handle.write(payload)


def load_map(path: Path) -> dict:
    with gzip.open(path, "rb") as handle:
        coverage_map = json.loads(handle.read())
    if coverage_map.get("version") != MAP_VERSION:
        raise ValueError(f"{path}: map version {coverage_map.get('version')!r}, expected {MAP_VERSION}")
    return coverage_map


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build the coverage test-selection map from a combined coverage data file recorded with --cov-context=test."
    )
    parser.add_argument("--data", type=Path, required=True, help="Combined coverage data file.")
    parser.add_argument("--out", type=Path, required=True, help="Where to write the gzipped JSON map.")
    parser.add_argument("--root", type=Path, default=Path(), help="Checkout the coverage run measured.")
    parser.add_argument(
        "--measured-prefix",
        action="append",
        default=[],
        help="Absolute prefix to strip from measured paths (default: the resolved --root).",
    )
    parser.add_argument("--commit", default="", help="Commit the coverage run measured.")
    args = parser.parse_args(argv)

    root = args.root.resolve()
    prefixes = [p.rstrip("/") + "/" for p in (args.measured_prefix or [str(root)])]
    coverage_map = build(args.data, root, prefixes, args.commit)
    if not coverage_map["files"]:
        print("coverage_map: no measured file maps under the given root/prefix", file=sys.stderr)
        return 1
    write_map(coverage_map, args.out)
    pairs = sum(len(tests) for scopes in coverage_map["files"].values() for tests in scopes.values())
    print(
        f"coverage_map: {len(coverage_map['tests'])} tests, {len(coverage_map['files'])} files, "
        f"{pairs} scope-test pairs, {args.out.stat().st_size} bytes"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
