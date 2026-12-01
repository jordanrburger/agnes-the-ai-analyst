#!/usr/bin/env python3
from __future__ import annotations

import argparse
import ast
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DOMAINS = REPO_ROOT / "tests" / "remote" / "domains.yaml"
SUITE_PREFIX = "tests/remote/"
NODE_SEPARATOR = "::"
TEST_FILE_GLOB = "test_*.py"
TEST_FUNCTION_PREFIX = "test_"
SUPPORTED_VERSION = 1
TOP_KEYS = frozenset({"version", "fallback", "labels", "prefixes"})

EXIT_OK = 0
EXIT_BAD = 1
EXIT_USAGE = 2


class DomainError(Exception):
    pass


@dataclass(frozen=True)
class Domain:
    label: str
    mapped: bool
    prefix: str | None


@dataclass(frozen=True)
class DomainMap:
    labels: Mapping[str, str]
    fallback: str
    prefixes: Mapping[str, str]

    def resolve(self, test_id: str) -> Domain:
        node = normalize(test_id)
        matches = [prefix for prefix in self.prefixes if node.startswith(prefix)]
        if not matches:
            return Domain(self.fallback, False, None)
        best = max(matches, key=len)
        return Domain(self.prefixes[best], True, best)


def normalize(test_id: str) -> str:
    node = test_id.strip().replace("\\", "/")
    marker = "/" + SUITE_PREFIX
    path, separator, rest = node.partition(NODE_SEPARATOR)
    if marker in path:
        path = SUITE_PREFIX + path.split(marker, 1)[1]
    path = path.removeprefix("./")
    if not path.startswith(SUITE_PREFIX):
        path = SUITE_PREFIX + path
    return path + separator + rest


def _prefix_problem(prefix: str) -> str | None:
    if not prefix.startswith(SUITE_PREFIX) or prefix == SUITE_PREFIX:
        return f"must name a directory, file or test under {SUITE_PREFIX}"
    path, separator, name = prefix.partition(NODE_SEPARATOR)
    if separator:
        if not path.endswith(".py") or not name.startswith(TEST_FUNCTION_PREFIX):
            return f"a test prefix must be <file>.py{NODE_SEPARATOR}{TEST_FUNCTION_PREFIX}<name>"
        return None
    if not (path.endswith("/") or path.endswith(".py")):
        return "a directory ends with '/', a file with '.py'"
    return None


def load_domains(path: Path = DEFAULT_DOMAINS) -> DomainMap:
    try:
        raw = yaml.safe_load(path.read_text())
    except (OSError, yaml.YAMLError) as exc:
        raise DomainError(f"cannot read {path}: {type(exc).__name__}") from exc
    if not isinstance(raw, dict) or set(raw) != TOP_KEYS:
        raise DomainError(f"{path.name}: needs exactly the keys {sorted(TOP_KEYS)}")
    if raw["version"] != SUPPORTED_VERSION:
        raise DomainError(f"{path.name}: version {raw['version']!r} is not {SUPPORTED_VERSION}")
    labels, fallback, prefixes = raw["labels"], raw["fallback"], raw["prefixes"]
    if (
        not isinstance(labels, dict)
        or not labels
        or not all(
            isinstance(label, str) and isinstance(meaning, str) and meaning.strip() for label, meaning in labels.items()
        )
    ):
        raise DomainError(f"{path.name}: 'labels' must map each label to a non-empty meaning")
    if fallback not in labels:
        raise DomainError(f"{path.name}: fallback {fallback!r} is not one of the labels")
    if not isinstance(prefixes, dict) or not prefixes:
        raise DomainError(f"{path.name}: 'prefixes' must be a non-empty mapping")
    problems = []
    for prefix, label in prefixes.items():
        shape = _prefix_problem(prefix) if isinstance(prefix, str) else "must be a string"
        if shape:
            problems.append(f"{prefix!r}: {shape}")
        if label not in labels:
            problems.append(f"{prefix!r}: {label!r} is not one of the labels")
    if problems:
        raise DomainError(f"{path.name}: " + "; ".join(problems))
    return DomainMap(dict(labels), fallback, dict(prefixes))


@cache
def _default_map() -> DomainMap:
    return load_domains()


def domain_for(test_id: str, domains: DomainMap | None = None) -> tuple[str, bool]:
    domain = (domains or _default_map()).resolve(test_id)
    return domain.label, domain.mapped


def suite_files(root: Path = REPO_ROOT) -> list[str]:
    return sorted(path.relative_to(root).as_posix() for path in (root / SUITE_PREFIX).rglob(TEST_FILE_GLOB))


def _test_names(file_path: Path) -> set[str]:
    tree = ast.parse(file_path.read_text())
    return {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith(TEST_FUNCTION_PREFIX)
    }


def check(domains: DomainMap, root: Path = REPO_ROOT) -> list[str]:
    files = suite_files(root)
    if not files:
        return [f"found no {TEST_FILE_GLOB} under {SUITE_PREFIX}"]
    whole_file = {prefix for prefix in domains.prefixes if NODE_SEPARATOR not in prefix}
    problems = [
        f"no domain: {file_path}"
        for file_path in files
        if not any(
            file_path == prefix or (prefix.endswith("/") and file_path.startswith(prefix)) for prefix in whole_file
        )
    ]
    for prefix in domains.prefixes:
        path, separator, name = prefix.partition(NODE_SEPARATOR)
        if separator:
            if path not in files:
                problems.append(f"matches no test file: {prefix}")
            elif not any(test.startswith(name) for test in _test_names(root / path)):
                problems.append(f"matches no test in {path}: {prefix}")
        elif not any(file_path == path or (path.endswith("/") and file_path.startswith(path)) for file_path in files):
            problems.append(f"matches no test file: {prefix}")
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Read tests/remote/domains.yaml. 'resolve' prints the domain:* Linear label of each test node id or path "
            "as JSON lines (the longest matching prefix wins; an unmapped test gets the fallback with mapped=false); "
            "'check' fails when a test file under tests/remote has no domain or an entry matches no test."
        )
    )
    parser.add_argument("command", choices=("resolve", "check"))
    parser.add_argument("tests", nargs="*")
    parser.add_argument("--domains", type=Path, default=DEFAULT_DOMAINS)
    args = parser.parse_args(argv)
    try:
        domains = load_domains(args.domains)
    except DomainError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    if args.command == "check":
        problems = check(domains)
        for problem in problems:
            print(problem)
        return EXIT_BAD if problems else EXIT_OK
    for test_id in args.tests:
        domain = domains.resolve(test_id)
        print(json.dumps({"test": test_id, "label": domain.label, "mapped": domain.mapped, "prefix": domain.prefix}))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
