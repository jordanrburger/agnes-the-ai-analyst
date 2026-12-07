#!/usr/bin/env python3
from __future__ import annotations

import argparse
import importlib.util
import json
import posixpath
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from types import ModuleType
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DOMAINS = REPO_ROOT / "tests" / "remote" / "domains.yaml"
SHARDS_SCRIPT = Path(__file__).resolve().with_name("shards.py")
GROUPING_SCRIPT = Path(__file__).resolve().with_name("summarize_junit.py")
SUITE_PREFIX = "tests/remote/"
NODE_SEPARATOR = "::"
SUPPORTED_VERSION = 1
TOP_KEYS = frozenset({"version", "fallback", "labels", "prefixes"})
PATH_SEGMENT = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")
TEST_NAME_PREFIX = re.compile(r"^test_[A-Za-z0-9_]*(?:\[[^\[\]\s\\\x00-\x1f\x7f]+\])?$")
LABEL_PATTERN = re.compile(r"^domain:[a-z0-9]+(?:-[a-z0-9]+)*$")
PARAMETER_OPEN = "["
PARAMETER_CLOSE = "]"
SHOWN_VALUE_CHARS = 80

EXIT_OK = 0
EXIT_BAD = 1
EXIT_USAGE = 2


class DomainError(Exception):
    pass


def _show(value: object) -> str:
    if isinstance(value, str) and len(value) <= SHOWN_VALUE_CHARS:
        return repr(value)
    return f"<{type(value).__name__}>"


class _UniqueKeyLoader(yaml.SafeLoader):
    pass


def _construct_unique_mapping(loader: _UniqueKeyLoader, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
    seen: set[Any] = set()
    for key_node, _ in node.value:
        line = key_node.start_mark.line + 1
        if key_node.tag == "tag:yaml.org,2002:merge":
            raise DomainError(f"merge keys are not supported (line {line})")
        key = loader.construct_object(key_node, deep=deep)
        if not isinstance(key, (str, int)) or isinstance(key, bool):
            raise DomainError(f"key {_show(key)} must be a string (line {line})")
        if key in seen:
            raise DomainError(f"key {_show(key)} is declared twice (line {line})")
        seen.add(key)
    return loader.construct_mapping(node, deep=deep)


_UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_unique_mapping)


@dataclass(frozen=True)
class Domain:
    label: str
    mapped: bool
    prefix: str | None


def _split(node: str) -> tuple[str, str | None]:
    path, separator, rest = node.partition(NODE_SEPARATOR)
    return path, rest if separator else None


def test_name(rest: str) -> str:
    qualified = rest.split(PARAMETER_OPEN, 1)[0]
    return qualified.rsplit(NODE_SEPARATOR, 1)[-1]


def parameter(rest: str) -> str | None:
    _, separator, tail = rest.partition(PARAMETER_OPEN)
    if not separator or not tail.endswith(PARAMETER_CLOSE):
        return None
    return tail[: -len(PARAMETER_CLOSE)]


def _parameter_matches(wanted: str | None, rest: str) -> bool:
    return wanted is None or parameter(rest) == wanted


def prefix_matches(prefix: str, node: str) -> bool:
    path, rest = _split(_grouping().group_key(node)[0])
    prefix_path, prefix_name = _split(prefix)
    if prefix_name is not None:
        name_prefix, _, wanted = prefix_name.partition(PARAMETER_OPEN)
        wanted_parameter = wanted.removesuffix(PARAMETER_CLOSE) if wanted else None
        return (
            path == prefix_path
            and rest is not None
            and test_name(rest).startswith(name_prefix)
            and _parameter_matches(wanted_parameter, rest)
        )
    if prefix_path.endswith("/"):
        return path.startswith(prefix_path)
    return path == prefix_path


@dataclass(frozen=True)
class DomainMap:
    labels: Mapping[str, str]
    fallback: str
    prefixes: Mapping[str, str]

    def resolve(self, test_id: str) -> Domain:
        node = normalize(test_id)
        matches = [prefix for prefix in self.prefixes if prefix_matches(prefix, node)]
        if not matches:
            return Domain(self.fallback, False, None)
        best = max(matches, key=lambda prefix: (len(prefix), PARAMETER_OPEN in prefix))
        return Domain(self.prefixes[best], True, best)


def normalize(test_id: str) -> str:
    raw_path, rest = _split(test_id.strip())
    path = _suite_path(raw_path.replace("\\", "/"))
    if rest is None:
        return _module_record_path(path)
    return path + NODE_SEPARATOR + rest


def _suite_path(path: str) -> str:
    absolute = _is_absolute(path)
    drive, path = (path[:2], path[2:]) if absolute and not path.startswith("/") else ("", path)
    leading = "/" if absolute else ""
    path = leading + "/".join(segment for segment in path.split("/") if segment not in ("", "."))
    marker = "/" + SUITE_PREFIX
    local_suite = posixpath.normpath(REPO_ROOT.as_posix()).rstrip("/") + marker
    if absolute:
        path = posixpath.normpath(path)
        if not drive and path.startswith(local_suite):
            return SUITE_PREFIX + path.removeprefix(local_suite)
        if marker not in path + "/":
            return drive + path
        return SUITE_PREFIX + (path + "/").rsplit(marker, 1)[1].rstrip("/")
    if not (path + "/").startswith(SUITE_PREFIX):
        path = SUITE_PREFIX + path
    path = posixpath.normpath(path)
    if not (path + "/").startswith(SUITE_PREFIX):
        return "../" + path
    return path


def _module_record_path(path: str) -> str:
    dotted_suite = SUITE_PREFIX.replace("/", ".")
    module = path.removeprefix(SUITE_PREFIX)
    if "/" in module or not module.startswith(dotted_suite) or module.endswith(".py"):
        return path
    return module.replace(".", "/") + ".py"


def _is_absolute(path: str) -> bool:
    return path.startswith("/") or (len(path) > 2 and path[1] == ":" and path[2] == "/")


def _prefix_problem(prefix: str) -> str | None:
    if not prefix.startswith(SUITE_PREFIX) or prefix == SUITE_PREFIX:
        return f"must name a directory, file or test under {SUITE_PREFIX}"
    path, name = _split(prefix)
    segments = path.removeprefix(SUITE_PREFIX).split("/")
    is_directory = path.endswith("/")
    if is_directory:
        segments = segments[:-1]
    if not all(PATH_SEGMENT.fullmatch(segment) for segment in segments):
        return "path segments must be plain names (no '', '.', '..' or backslash)"
    if name is not None:
        if (
            is_directory
            or not path.endswith(".py")
            or not (TEST_NAME_PREFIX.fullmatch(name) and name.isascii() and name.isprintable())
        ):
            return f"a test prefix must be <file>.py{NODE_SEPARATOR}test_<name>, optionally followed by [<parameter>]"
        return None
    if not (is_directory or path.endswith(".py")):
        return "a directory ends with '/', a file with '.py'"
    return None


def load_domains(path: Path = DEFAULT_DOMAINS) -> DomainMap:
    try:
        raw = yaml.load(path.read_text(encoding="utf-8"), Loader=_UniqueKeyLoader)
    except DomainError as exc:
        raise DomainError(f"{path.name}: {exc}") from exc
    except (
        OSError,
        ValueError,
        LookupError,
        ArithmeticError,
        AttributeError,
        TypeError,
        RecursionError,
        yaml.YAMLError,
    ) as exc:
        raise DomainError(f"cannot read {path}: {type(exc).__name__}") from exc
    if not isinstance(raw, dict) or set(raw) != TOP_KEYS:
        raise DomainError(f"{path.name}: needs exactly the keys {sorted(TOP_KEYS)}")
    if type(raw["version"]) is not int or raw["version"] != SUPPORTED_VERSION:
        raise DomainError(f"{path.name}: version {_show(raw['version'])} is not {SUPPORTED_VERSION}")
    labels, fallback, prefixes = raw["labels"], raw["fallback"], raw["prefixes"]
    if (
        not isinstance(labels, dict)
        or not labels
        or not all(
            isinstance(label, str) and LABEL_PATTERN.fullmatch(label) and isinstance(meaning, str) and meaning.strip()
            for label, meaning in labels.items()
        )
    ):
        raise DomainError(f"{path.name}: 'labels' must map each domain:<name> label to a non-empty meaning")
    if not isinstance(fallback, str) or fallback not in labels:
        raise DomainError(f"{path.name}: fallback {_show(fallback)} is not one of the labels")
    if not isinstance(prefixes, dict) or not prefixes:
        raise DomainError(f"{path.name}: 'prefixes' must be a non-empty mapping")
    problems = []
    for prefix, label in prefixes.items():
        shape = _prefix_problem(prefix) if isinstance(prefix, str) else "must be a string"
        if shape:
            problems.append(f"{_show(prefix)}: {shape}")
        if not isinstance(label, str) or label not in labels:
            problems.append(f"{_show(prefix)}: {_show(label)} is not one of the labels")
    if problems:
        raise DomainError(f"{path.name}: " + "; ".join(problems))
    return DomainMap(dict(labels), fallback, dict(prefixes))


@cache
def _grouping() -> ModuleType:
    return _load_script("rc_domains_grouping", GROUPING_SCRIPT)


@cache
def _default_map() -> DomainMap:
    return load_domains()


def domain_for(test_id: str, domains: DomainMap | None = None) -> tuple[str, bool]:
    domain = (domains or _default_map()).resolve(test_id)
    return domain.label, domain.mapped


def _load_script(name: str, script: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, script)
    if spec is None or spec.loader is None:
        raise DomainError(f"cannot load {script}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def collect_node_ids() -> list[str]:
    shards = _load_script("rc_shards_for_domains", SHARDS_SCRIPT)
    try:
        return shards.collect_node_ids()
    except shards.ShardError as exc:
        raise DomainError(str(exc)) from exc


def _printable(text: str) -> str:
    return text.encode("ascii", "backslashreplace").decode("ascii")


def check(domains: DomainMap, node_ids: Iterable[str]) -> list[str]:
    nodes = sorted({normalize(node_id) for node_id in node_ids})
    problems = [] if nodes else [f"collecting {SUITE_PREFIX} found no test"]
    files = sorted({_split(node)[0] for node in nodes})
    whole_file = [prefix for prefix in domains.prefixes if NODE_SEPARATOR not in prefix]
    problems += [
        f"no domain (add it to {SUITE_PREFIX}domains.yaml; when no domain clearly owns it, {domains.fallback}): {file_path}"
        for file_path in files
        if not any(prefix_matches(prefix, file_path) for prefix in whole_file)
    ]
    problems += [
        f"matches no collected test: {_printable(prefix)}"
        for prefix in domains.prefixes
        if not any(prefix_matches(prefix, node) for node in nodes)
    ]
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Read tests/remote/domains.yaml. 'resolve' prints the domain:* Linear label of each test node id or path "
            "as JSON lines (the longest matching prefix wins; an unmapped test gets the fallback with mapped=false); "
            "'check' collects tests/remote and fails when a test file has no domain or an entry matches no test."
        )
    )
    parser.add_argument("command", choices=("resolve", "check"))
    parser.add_argument("tests", nargs="*")
    parser.add_argument("--domains", type=Path, default=DEFAULT_DOMAINS)
    args, extra = parser.parse_known_args(argv)
    if extra:
        args = parser.parse_intermixed_args(argv)
    if args.command == "check" and args.tests:
        parser.error("check takes no test ids")
    if args.command == "resolve" and not args.tests:
        parser.error("resolve needs at least one test id")
    try:
        domains = load_domains(args.domains)
        if args.command == "check":
            problems = check(domains, collect_node_ids())
            for problem in problems:
                print(problem)
            return EXIT_BAD if problems else EXIT_OK
    except DomainError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    for test_id in args.tests:
        domain = domains.resolve(test_id)
        print(json.dumps({"test": test_id, "label": domain.label, "mapped": domain.mapped, "prefix": domain.prefix}))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
