#!/usr/bin/env python3
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import math
import posixpath
import re
import subprocess
import sys
from collections import defaultdict
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import NamedTuple

from scripts.ci.shard_files import ID_SEPARATOR, file_weights, is_test_id, node_base, select_units, weights_for
from scripts.dev.impacted_tests import (
    ALWAYS_RUN,
    MAX_SELECTED_TIME_SHARE,
    MERGE_MAGNETS,
    TOO_BROAD,
    is_test_path,
    recorded_time_share,
    select_for_paths,
    smoke_tests,
)

FULL = "full"
DOCS = "docs"
IMPACTED = "impacted"
SAMPLE = "sample"
COVERAGE = "coverage"
SAMPLE_TIME_SHARE = 0.30
SAMPLE_MIN_SHARE = 0.15
TESTS_ARG_MAX_BYTES = 100_000
QUEUE_ONLY = "queue-only"
PR_SELECTION_CAP = 0.75

_SHA_PATTERN = re.compile(r"^[0-9a-f]{7,40}$")
_TEST_FILE = re.compile(r"^(tests|connectors)/(?:[A-Za-z0-9_.-]+/)*test_[A-Za-z0-9_]+\.py$")
_MARKDOWN_TREES = ("docs/", ".claude/", ".github/", "changelog.d/")
_ROOT_FILES = frozenset({"LICENSE"})
_DOCS_ONLY_TREES = ("docs/product/product-pages/",)
_RUNTIME_ROOTS = ("app", "src", "cli", "services", "connectors", "config", "scripts")
_SELF = "scripts/ci/ci_scope.py"
_PATH_WORD = re.compile(r"[/_.-]+")
# Basenames too common to identify a file on their own: runtime code names
# them in unrelated senses (a workspace allowlist holding "README.md"). A
# markdown file inside a tree with one of these names counts as read only when
# one runtime file names its full path, or names both the basename and the
# tree root (a path joined from parts, e.g. ROOT / "docs" / "README.md").
_GENERIC_BASENAMES = frozenset({"README.md", "CLAUDE.md", "AGENTS.md", "SKILL.md", "CHANGELOG.md", "index.md"})
_CONTRIBUTOR_ROUTER = frozenset({"CLAUDE.md", "AGENTS.md"})

IMPACTABLE_ROOTS = (
    "src/",
    "app/",
    "cli/",
    "connectors/",
    "services/",
    "scripts/",
    "tests/",
    "web/",
    "docs/c4/",
    "docs/diagrams/agnes-c4-",
)
WEB_ROOT = "web/"
WEB_INPUTS = (WEB_ROOT, "tests/snapshots/openapi.json", "tests/snapshots/chat_frames.json")
WEB_SOURCE_SUFFIXES = (".ts", ".tsx", ".js", ".mjs")
_RELATIVE_PATH = re.compile(r"""['"`](\.\.?/[^'"`\s?]*)""")
DOCKER_BUILD_INPUTS = (
    "Dockerfile",
    ".dockerignore",
    ".github/workflows/ci.yml",
    "docker-compose.ci.yml",
    "scripts/smoke-test.sh",
)
MAIN_SUITE = (["tests", "connectors"], ["tests/db_pg"])
PG_SUITE = (["tests/db_pg"], [])
DURATIONS = ".test_durations"
PACKAGE_FILES = ("conftest.py", "__init__.py")

Matcher = Callable[[str], bool]


def is_markdown_only_path(path: str) -> bool:
    if path in _ROOT_FILES or path.startswith(_DOCS_ONLY_TREES):
        return True
    if not path.endswith(".md"):
        return False
    return "/" not in path or path.startswith(_MARKDOWN_TREES)


def _tree_matcher(tree: str) -> Matcher:
    return lambda literal: literal == tree or literal.startswith(f"{tree}/")


def _file_matcher(name: str) -> Matcher:
    return lambda literal: literal == name or literal.endswith(f"/{name}")


def _any_markdown_glob(literal: str) -> bool:
    return "*.md" in literal


def matchers_for(paths: Iterable[str]) -> list[Matcher]:
    matchers: list[Matcher] = [_any_markdown_glob]
    for path in paths:
        if "/" in path:
            matchers.append(_tree_matcher(path.split("/", 1)[0]))
        else:
            matchers.append(_file_matcher(path))
    return matchers


def _docstring_nodes(tree: ast.AST) -> set[int]:
    owners = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, owners) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                found.add(id(first.value))
    return found


def string_literals(source: str) -> set[str]:
    tree = ast.parse(source)
    docstrings = _docstring_nodes(tree)
    return {
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings
    }


def _run_git(repo_dir: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(repo_dir), *args], capture_output=True, text=True, check=False)


def tracked_test_files(repo_dir: Path) -> list[str]:
    listing = _run_git(repo_dir, "ls-files", "--", "tests", "connectors")
    if listing.returncode != 0:
        raise RuntimeError(f"git ls-files failed: {listing.stderr.strip()}")
    return [path for path in listing.stdout.splitlines() if _TEST_FILE.match(path)]


def _names_file(relative: str) -> Matcher:
    if "/" in relative:
        return lambda literal: relative in literal
    return lambda literal: literal == relative or literal.endswith(f"/{relative}")


def _relative_to_tree(path: str) -> str:
    return path.split("/", 1)[1] if "/" in path else path


def tracked_runtime_files(repo_dir: Path) -> list[str]:
    listing = _run_git(repo_dir, "ls-files", "--", *_RUNTIME_ROOTS)
    if listing.returncode != 0:
        raise RuntimeError(f"git ls-files failed: {listing.stderr.strip()}")
    return [
        path
        for path in listing.stdout.splitlines()
        if path.endswith(".py") and path != _SELF and not _TEST_FILE.match(path) and "/tests/" not in path
    ]


def _runtime_matcher(path: str) -> Callable[[set[str]], bool]:
    relative = _relative_to_tree(path)
    names = _names_file(relative)
    if relative == path or relative not in _GENERIC_BASENAMES:
        return lambda literals: any(names(literal) for literal in literals)
    names_root = _tree_matcher(path.split("/", 1)[0])
    return lambda literals: (
        any(path in literal for literal in literals)
        or (any(names(literal) for literal in literals) and any(names_root(literal) for literal in literals))
    )


def runtime_consumer(repo_dir: Path, changed: Iterable[str]) -> tuple[str, str] | None:
    matchers = [(path, _runtime_matcher(path)) for path in changed if path not in _CONTRIBUTOR_ROUTER]
    for source in tracked_runtime_files(repo_dir):
        literals = string_literals((repo_dir / source).read_text(encoding="utf-8"))
        for path, matcher in matchers:
            if matcher(literals):
                return path, source
    return None


def select_tests(repo_dir: Path, changed: Iterable[str]) -> list[str]:
    matchers = matchers_for(changed)
    selected = {path for path in ALWAYS_RUN if (repo_dir / path).is_file()}
    for path in tracked_test_files(repo_dir):
        literals = string_literals((repo_dir / path).read_text(encoding="utf-8"))
        if any(matcher(literal) for literal in literals for matcher in matchers):
            selected.add(path)
    return sorted(selected)


def _names_exactly(path: str) -> Matcher:
    if "/" in path:
        return lambda literal: path in literal
    return _file_matcher(path)


def _listed_directories(path: str) -> list[str]:
    parts = path.split("/")[:-1]
    return ["/".join(parts[:depth]) for depth in range(1, len(parts) + 1)] or ["."]


def _tests_changed_since(repo_dir: Path, commit: str, head_sha: str) -> set[str]:
    diff = _run_git(repo_dir, "diff", "--no-renames", "--name-only", commit, head_sha, "--", "tests", "connectors")
    if diff.returncode != 0:
        raise RuntimeError(f"diff from the measured commit {commit} failed: {diff.stderr.strip()}")
    return {path for path in diff.stdout.splitlines() if _TEST_FILE.match(path)}


def select_readers(repo_dir: Path, changed: Iterable[str], reads: dict, head_sha: str) -> list[str]:
    changed = list(changed)
    readers, listers = reads["readers"], reads["listers"]
    selected = {path for path in ALWAYS_RUN if (repo_dir / path).is_file()}
    for path in changed:
        if path in readers:
            selected.update(readers[path])
        else:
            parent = _parent(path)
            selected.update(test for read, tests in readers.items() if _parent(read) == parent for test in tests)
        for directory in _listed_directories(path):
            selected.update(listers.get(directory, ()))
    fresh = _tests_changed_since(repo_dir, reads["commit"], head_sha)
    exact = [_names_exactly(path) for path in changed if "/" in path or path not in _GENERIC_BASENAMES]
    broad = matchers_for(changed)
    for path in tracked_test_files(repo_dir):
        matchers = broad if path in fresh else exact
        if not matchers:
            continue
        literals = string_literals((repo_dir / path).read_text(encoding="utf-8"))
        if any(matcher(literal) for literal in literals for matcher in matchers):
            selected.add(path)
    return sorted(path for path in selected if (repo_dir / path).is_file())


def markdown_lane_tests(
    repo_dir: Path, changed: list[str], head_sha: str, reads_path: Path | None
) -> tuple[list[str], str]:
    from scripts.ci.markdown_reads import load

    fallback = "so the tests that name the changed paths"
    if reads_path is None:
        return select_tests(repo_dir, changed), f"no measured markdown reads, {fallback}"
    try:
        reads = load(reads_path)
        tests = select_readers(repo_dir, changed, reads, head_sha)
    except (OSError, ValueError, TypeError, RuntimeError) as error:
        return select_tests(repo_dir, changed), f"measured markdown reads unusable ({error}), {fallback}"
    measured = f"read or listed by the tests measured at {str(reads['commit'])[:10]} on {reads.get('created', '?')}"
    return tests, measured


def changed_paths(repo_dir: Path, base_sha: str, head_sha: str) -> list[str]:
    merge_base = _run_git(repo_dir, "merge-base", base_sha, head_sha)
    if merge_base.returncode != 0:
        raise RuntimeError(f"git merge-base {base_sha} {head_sha} failed: {merge_base.stderr.strip()}")
    diff = _run_git(repo_dir, "diff", "--no-renames", "--name-only", merge_base.stdout.strip(), head_sha, "--")
    if diff.returncode != 0:
        raise RuntimeError(f"git diff failed: {diff.stderr.strip()}")
    return [line for line in diff.stdout.splitlines() if line.strip()]


def in_test_tree(path: str) -> bool:
    return path.startswith("tests/") or (path.startswith("connectors/") and "/tests/" in path)


def _parent(path: str) -> str:
    return path.rsplit("/", 1)[0] if "/" in path else ""


def _module_tokens(path: str) -> list[str]:
    if not path.endswith(".py"):
        return [path]
    module = path[: -len(".py")].replace("/", ".")
    package, _, leaf = module.rpartition(".")
    if leaf == "__init__":
        return [path, package]
    return [path, module, f"{package} import {leaf}"]


def _grep_files(repo_dir: Path, tokens: list[str], *pathspecs: str) -> set[str]:
    patterns = [arg for token in tokens for arg in ("-e", token)]
    result = _run_git(repo_dir, "grep", "--files-with-matches", "--fixed-strings", *patterns, "--", *pathspecs)
    if result.returncode not in (0, 1):
        raise RuntimeError(f"git grep failed: {result.stderr.strip()}")
    return set(result.stdout.splitlines())


def _subtree(test_files: list[str], directory: str) -> set[str]:
    return {path for path in test_files if not directory or path.startswith(f"{directory}/")}


def support_consumers(repo_dir: Path, path: str, test_files: list[str]) -> set[str]:
    directories = {_parent(path)} if path.rsplit("/", 1)[-1] in PACKAGE_FILES else set()
    named = set(select_for_paths(repo_dir, [path])[0])
    pending, seen = [path], set()
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        hits = _grep_files(repo_dir, _module_tokens(current), ":(glob)**/conftest.py", "tests", "connectors")
        for hit in hits - {current}:
            if is_test_path(hit):
                named.add(hit)
            elif hit.rsplit("/", 1)[-1] == "conftest.py":
                directories.add(_parent(hit))
                pending.append(hit)
            elif hit.endswith(".py") and in_test_tree(hit):
                pending.append(hit)
    if not named and not directories:
        nearest = _parent(path)
        while nearest and not _subtree(test_files, nearest):
            nearest = _parent(nearest)
        directories.add(nearest)
    return named.union(*(_subtree(test_files, directory) for directory in directories))


def _named_by_no_test(repo_dir: Path, path: str) -> bool:
    selected, _ = select_for_paths(repo_dir, [path])
    return not selected and selected is not TOO_BROAD


def test_area(path: str) -> str:
    parts = path.split("/")
    if parts[0] == "connectors" and len(parts) > 2:
        return parts[1]
    return parts[-1].removeprefix("test_").removesuffix(".py").split("_")[0]


def touched_areas(paths: Iterable[str], areas: set[str]) -> set[str]:
    paths = list(paths)
    if set(paths) & {*MERGE_MAGNETS, DURATIONS}:
        return set(areas)
    touched: set[str] = set()
    for path in paths:
        if is_test_path(path):
            touched.add(test_area(path))
            continue
        hits = set(_PATH_WORD.split(path)) & areas
        if not hits:
            return set(areas)
        touched |= hits
    return (touched & areas) or set(areas)


def _sample_rank(head_sha: str, path: str) -> str:
    return hashlib.sha256(f"{head_sha}:{path}".encode()).hexdigest()


def sample_area(files: Iterable[str], weights: dict[str, float], head_sha: str) -> list[str]:
    ranked = sorted(files, key=lambda candidate: _sample_rank(head_sha, candidate))
    total = sum(weights[path] for path in ranked)
    target = SAMPLE_TIME_SHARE * total
    chosen: list[str] = []
    spent = 0.0
    for path in ranked:
        if spent >= target:
            break
        if spent + weights[path] - target <= target - spent:
            chosen.append(path)
            spent += weights[path]
    if spent < SAMPLE_MIN_SHARE * total or not chosen:
        skipped = [path for path in ranked if path not in chosen]
        chosen.append(min(skipped, key=lambda path: (weights[path], _sample_rank(head_sha, path))))
    return chosen


def stratified_sample(
    repo_dir: Path, paths: list[str], head_sha: str, durations: dict[str, float]
) -> tuple[list[str], set[str]]:
    test_files = [path for path in tracked_test_files(repo_dir) if in_test_tree(path)]
    weights = file_weights(test_files, durations)
    by_area: dict[str, list[str]] = defaultdict(list)
    for path in test_files:
        by_area[test_area(path)].append(path)
    areas = touched_areas(paths, set(by_area))
    sample = [path for area in sorted(areas) for path in sample_area(by_area[area], weights, head_sha)]
    return sample, areas


def sample_scope(
    repo_dir: Path, changed: list[str], paths: list[str], head_sha: str, why: str
) -> tuple[str, list[str], str]:
    try:
        durations = json.loads((repo_dir / DURATIONS).read_text())
        sample, areas = stratified_sample(repo_dir, paths, head_sha, durations)
        named, _ = select_for_paths(repo_dir, changed)
    except (OSError, ValueError, RuntimeError) as error:
        return FULL, [], f"{why}; the stratified sample failed: {error}"
    edited = [path for path in changed if is_test_path(path) and (repo_dir / path).is_file()]
    tests = sorted({*sample, *named, *edited, *smoke_tests(repo_dir)})
    share = recorded_time_share(repo_dir, set(tests))
    return (
        SAMPLE,
        tests,
        (
            f"{why}; running a {SAMPLE_TIME_SHARE:.0%} sample of {len(areas)} areas plus the smoke set "
            f"and {len(named)} test files that name the changed paths: "
            f"{len(tests)} test files, ~{share:.0%} of the recorded runtime"
        ),
    )


def selected_selector(value: str) -> str:
    return COVERAGE if value == COVERAGE else IMPACTED


def queue_selected(value: str) -> bool:
    return value == "selected"


def _fits(tests: list[str], limit: int) -> bool:
    return len(" ".join(tests).encode()) <= limit


def fit_argument_limit(tests: list[str], limit: int) -> list[str] | None:
    if _fits(tests, limit):
        return tests
    widened = list(dict.fromkeys(entry.split(ID_SEPARATOR, 1)[0] for entry in tests))
    return widened if _fits(widened, limit) else None


def coverage_scope(
    repo_dir: Path,
    base_sha: str,
    head_sha: str,
    map_path: Path | None,
    sample_hot_scopes: bool = False,
    finish_selection: bool = False,
) -> tuple[str, list[str], str]:
    from scripts.ci.coverage_map import load_map
    from scripts.ci.coverage_select import Repo, Selector

    coverage_map = None
    note = "no coverage map, rule layer only"
    if map_path is not None:
        try:
            coverage_map = load_map(map_path)
            note = (
                f"coverage map of {str(coverage_map.get('commit', ''))[:10]} built {coverage_map.get('created', '?')}"
            )
        except (OSError, ValueError, EOFError) as error:
            note = f"coverage map unusable ({error}), rule layer only"
    try:
        repo = Repo(repo_dir, base_sha, head_sha)
        selection = Selector(repo, coverage_map, sample_hot_scopes, finish_selection).run()
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
        return FULL, [], f"coverage selection failed: {error}"
    if selection.full:
        return (
            FULL,
            selection.selected_args(),
            f"coverage selector ({note}) asks for the full suite: {'; '.join(selection.full[:3])}",
        )
    tests = selection.pytest_args()
    if not tests:
        return IMPACTED, smoke_tests(repo_dir), f"coverage selector ({note}) selected nothing: the smoke set"
    ids = sum(1 for entry in tests if is_test_id(entry))
    sampled = (
        f"; {len(selection.hot)} hot scopes ran their close tests and a seeded sample of the rest"
        if selection.hot
        else ""
    )
    return (
        IMPACTED,
        tests,
        f"coverage selector ({note}): {len(tests) - ids} test files and {ids} test ids{sampled}",
    )


def selection_share(durations: dict[str, float], tests: Iterable[str]) -> float:
    total = sum(durations.values())
    entries = set(tests)
    ids = {entry for entry in entries if is_test_id(entry)}
    files = entries - ids
    chosen = sum(
        seconds
        for node, seconds in durations.items()
        if node.split(ID_SEPARATOR, 1)[0] in files or node_base(node) in ids
    )
    return chosen / total if total else 0.0


def impacted_scope(repo_dir: Path, changed: list[str], code: list[str], head_sha: str) -> tuple[str, list[str], str]:
    outside = next((path for path in code if not path.startswith(IMPACTABLE_ROOTS)), None)
    if outside:
        return sample_scope(
            repo_dir, changed, code, head_sha, f"{outside} is outside the trees the impacted selector maps to tests"
        )
    support = [path for path in code if in_test_tree(path) and not is_test_path(path)]
    try:
        selected, reason = select_for_paths(repo_dir, changed)
        if selected is TOO_BROAD:
            return sample_scope(
                repo_dir, changed, code, head_sha, f"impacted selector found no honest subset: {reason}"
            )
        test_files = [path for path in tracked_test_files(repo_dir) if in_test_tree(path)]
        consumers = set().union(*(support_consumers(repo_dir, path, test_files) for path in support))
        sources = [path for path in code if path.endswith(".py") and not is_test_path(path) and path not in support]
        untested = [path for path in sources if _named_by_no_test(repo_dir, path)]
    except RuntimeError as error:
        return FULL, [], f"impacted selection failed: {error}"
    union = {*selected, *consumers}
    share = recorded_time_share(repo_dir, union)
    if share > MAX_SELECTED_TIME_SHARE:
        return sample_scope(
            repo_dir,
            changed,
            code,
            head_sha,
            (
                f"{len(union)} test files including the consumers of {', '.join(support)} are ~{share:.0%} "
                f"of the recorded runtime, over the {MAX_SELECTED_TIME_SHARE:.0%} cap"
            ),
        )
    if untested:
        reason = f"{reason}; no test file names {', '.join(untested)}"
    if consumers:
        reason = f"{reason}; plus {len(consumers)} test files that load {', '.join(support)}"
    return IMPACTED, sorted({*union, *smoke_tests(repo_dir)}), f"impacted selector: {reason}"


def decide(
    repo_dir: Path,
    base_sha: str,
    head_sha: str,
    *,
    impacted: bool = False,
    selector: str = IMPACTED,
    coverage_map: Path | None = None,
    sample_hot_scopes: bool = False,
    markdown_reads: Path | None = None,
    finish_selection: bool = False,
) -> tuple[str, list[str], str]:
    for sha in (base_sha, head_sha):
        if not _SHA_PATTERN.match(sha):
            return FULL, [], f"{sha!r} does not look like a git SHA"
    try:
        changed = changed_paths(repo_dir, base_sha, head_sha)
    except RuntimeError as error:
        return FULL, [], str(error)
    if not changed and impacted:
        return IMPACTED, smoke_tests(repo_dir), "empty diff: the smoke set"
    if not changed:
        return FULL, [], "empty diff"
    code = [path for path in changed if not is_markdown_only_path(path)]
    if code and impacted and selector == COVERAGE:
        return coverage_scope(repo_dir, base_sha, head_sha, coverage_map, sample_hot_scopes, finish_selection)
    if code and impacted:
        return impacted_scope(repo_dir, changed, code, head_sha)
    if code:
        return FULL, [], f"non-markdown path changed: {code[0]}"
    try:
        consumer = runtime_consumer(repo_dir, changed)
        tests, source = markdown_lane_tests(repo_dir, changed, head_sha, markdown_reads)
    except (RuntimeError, SyntaxError, UnicodeDecodeError) as error:
        return FULL, [], f"test selection failed: {error}"
    if consumer and impacted and selector == COVERAGE:
        return coverage_scope(repo_dir, base_sha, head_sha, coverage_map, sample_hot_scopes, finish_selection)
    if consumer and impacted:
        return impacted_scope(repo_dir, changed, changed, head_sha)
    if consumer:
        return FULL, [], f"{consumer[0]} is read at runtime by {consumer[1]}"
    return DOCS, tests, f"markdown-only diff ({len(changed)} files), {len(tests)} test files: {source}"


class Plan(NamedTuple):
    scope: str
    tests: list[str]
    main_groups: list[int]
    pg_groups: list[int]
    web: bool
    reason: str
    selector: str = "full"
    summary: str = ""
    rule: str = ""


def full_suite_in_queue_only(value: str) -> bool:
    return value == QUEUE_ONLY


def _edited_tests(repo_dir: Path, base_sha: str, head_sha: str) -> list[str]:
    try:
        changed = changed_paths(repo_dir, base_sha, head_sha)
    except RuntimeError:
        return []
    return [path for path in changed if is_test_path(path) and (repo_dir / path).is_file()]


def _recorded_durations(repo_dir: Path) -> dict[str, float]:
    try:
        durations = json.loads((repo_dir / DURATIONS).read_text())
    except (OSError, ValueError):
        return {}
    return durations if isinstance(durations, dict) else {}


def _within_cap(tests: list[str], durations: dict[str, float]) -> list[str] | None:
    fitted = fit_argument_limit(tests, TESTS_ARG_MAX_BYTES)
    if fitted is None or selection_share(durations, fitted) > PR_SELECTION_CAP:
        return None
    return fitted


def seeded_sample(
    repo_dir: Path, kept: list[str], rest: list[str], head_sha: str, durations: dict[str, float]
) -> list[str]:
    weights: dict[str, float] = {}
    for roots, ignore in (MAIN_SUITE, PG_SUITE):
        suite = weights_for(roots, ignore, durations, repo_dir)
        weights.update(select_units(suite, [*kept, *rest], durations))
    budget = SAMPLE_TIME_SHARE * sum(durations.values()) - sum(weights.get(entry, 0.0) for entry in kept)
    chosen: list[str] = []
    for entry in sorted(set(rest) & set(weights), key=lambda candidate: _sample_rank(head_sha, candidate)):
        if weights[entry] <= budget:
            chosen.append(entry)
            budget -= weights[entry]
    return chosen


def queue_only_lane(
    repo_dir: Path, base_sha: str, head_sha: str, scope: str, tests: list[str], retest: list[str], reason: str
) -> tuple[list[str], str, str] | None:
    smoke = sorted(smoke_tests(repo_dir))
    edited = _edited_tests(repo_dir, base_sha, head_sha)
    selected = sorted({*tests, *retest, *smoke, *edited})
    durations = _recorded_durations(repo_dir)
    required = _within_cap(sorted({*smoke, *retest}), durations) if durations else None
    if retest and required is None:
        return None
    share = selection_share(durations, selected)
    asked = (
        "the full suite was asked for" if scope == FULL else f"the selection is ~{share:.0%} of the recorded runtime"
    )
    if not durations:
        return (
            smoke,
            f"{reason}; {DURATIONS} is unreadable, so the smoke set runs",
            f"{asked} and its size is unknown: the smoke set runs and the merge queue runs the full suite",
        )
    whole = _within_cap(selected, durations)
    if whole is not None and scope != FULL:
        return whole, reason, "the selection runs whole; the merge queue runs the tests outside it"
    if whole is not None:
        return (
            whole,
            (
                f"{reason}; the smoke set, the changed test files and "
                f"what the selector chose for the rest of the diff run: {len(whole)} entries"
            ),
            (
                f"{asked}: the pull request runs ~{selection_share(durations, whole):.0%} of the recorded runtime "
                "and the merge queue runs the full suite"
            ),
        )
    required = required or smoke
    kept = _within_cap(sorted({*required, *edited}), durations) or required
    rest = sorted(set(selected) - set(kept))
    sample = sorted({*kept, *seeded_sample(repo_dir, kept, rest, head_sha, durations)})
    sampled = _within_cap(sample, durations) or kept
    return (
        sampled,
        (
            f"{reason}; over the {PR_SELECTION_CAP:.0%} pull-request cap, so the smoke set, the changed test files "
            f"and a sample seeded by the head SHA up to {SAMPLE_TIME_SHARE:.0%} of the recorded runtime run: "
            f"{len(sampled)} of {len(selected)} entries"
        ),
        (
            f"{asked}, over the {PR_SELECTION_CAP:.0%} cap: the pull request runs "
            f"~{selection_share(durations, sampled):.0%} and the merge queue runs the "
            f"{len(selected) - len(sampled)} entries left out and the rest of the suite"
        ),
    )


def suite_groups(
    repo_dir: Path, suite: tuple[list[str], list[str]], tests: list[str], durations: dict[str, float], shards: int
) -> list[int]:
    roots, ignore = suite
    weights = weights_for(roots, ignore, durations, repo_dir)
    selected = select_units(weights, tests, durations)
    if not selected:
        return []
    per_shard = sum(weights.values()) / shards
    needed = math.ceil(sum(selected.values()) / per_shard) if per_shard else 1
    return list(range(1, min(shards, len(selected), max(1, needed)) + 1))


def full_plan(main_shards: int, pg_shards: int, reason: str, *, web: bool = True) -> Plan:
    return Plan(FULL, [], list(range(1, main_shards + 1)), list(range(1, pg_shards + 1)), web, reason)


def web_reads_outside(repo_dir: Path) -> set[str]:
    listing = _run_git(repo_dir, "ls-files", "--", WEB_ROOT)
    if listing.returncode != 0:
        raise RuntimeError(f"git ls-files failed: {listing.stderr.strip()}")
    named: set[str] = set()
    for source in listing.stdout.splitlines():
        if not source.endswith(WEB_SOURCE_SUFFIXES) or not (repo_dir / source).is_file():
            continue
        text = (repo_dir / source).read_text(encoding="utf-8")
        for match in _RELATIVE_PATH.finditer(text):
            target = posixpath.normpath(posixpath.join(posixpath.dirname(source), match.group(1)))
            if not target.startswith(("..", WEB_ROOT)):
                named.add(target)
    return named


def touches_web(repo_dir: Path, paths: Iterable[str]) -> bool:
    paths = list(paths)
    if any(path.startswith(WEB_INPUTS) for path in paths):
        return True
    return not web_reads_outside(repo_dir).isdisjoint(paths)


def _dockerignore_regex(pattern: str) -> re.Pattern[str]:
    out = []
    i = 0
    while i < len(pattern):
        char = pattern[i]
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
            continue
        if pattern.startswith("**", i):
            out.append(".*")
            i += 2
            continue
        if char == "*":
            out.append("[^/]*")
        elif char == "?":
            out.append("[^/]")
        elif char == "[":
            end = pattern.find("]", i + 2)
            if end == -1:
                out.append(re.escape(char))
            else:
                body = pattern[i + 1 : end]
                body = "^" + body[1:] if body.startswith("!") else body
                out.append("[" + body.replace("\\", "\\\\") + "]")
                i = end
        elif char == "\\" and i + 1 < len(pattern):
            i += 1
            out.append(re.escape(pattern[i]))
        else:
            out.append(re.escape(char))
        i += 1
    return re.compile("".join(out))


def dockerignore_rules(repo_dir: Path) -> list[tuple[bool, re.Pattern[str]]]:
    ignore = repo_dir / ".dockerignore"
    if not ignore.exists():
        return []
    rules = []
    for raw in ignore.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        negated = line.startswith("!")
        pattern = line[1:].strip() if negated else line
        pattern = pattern.strip("/")
        if pattern:
            rules.append((negated, _dockerignore_regex(pattern)))
    return rules


def in_docker_context(rules: list[tuple[bool, re.Pattern[str]]], path: str) -> bool:
    parts = path.split("/")
    prefixes = ["/".join(parts[: n + 1]) for n in range(len(parts))]
    excluded = False
    for negated, regex in rules:
        if any(regex.fullmatch(prefix) for prefix in prefixes):
            excluded = not negated
    return not excluded


def touches_docker_build(repo_dir: Path, paths: Iterable[str]) -> bool:
    rules = dockerignore_rules(repo_dir)
    return any(path in DOCKER_BUILD_INPUTS or in_docker_context(rules, path) for path in paths)


def plan(
    repo_dir: Path,
    base_sha: str,
    head_sha: str,
    *,
    impacted: bool,
    main_shards: int,
    pg_shards: int,
    also: Iterable[str] = (),
    selector: str = IMPACTED,
    coverage_map: Path | None = None,
    sample_hot_scopes: bool = False,
    markdown_reads: Path | None = None,
    queue_only: bool = False,
) -> Plan:
    lane = selector if impacted else "full"
    also = list(also)
    scope, tests, reason = decide(
        repo_dir,
        base_sha,
        head_sha,
        impacted=impacted,
        selector=selector,
        coverage_map=coverage_map,
        sample_hot_scopes=sample_hot_scopes,
        markdown_reads=markdown_reads,
        finish_selection=queue_only,
    )
    extra = sorted(set(also) - set(tests))
    if extra and scope in (IMPACTED, DOCS, SAMPLE):
        scope, tests = (SAMPLE if scope == SAMPLE else IMPACTED), sorted({*tests, *extra})
        reason = f"{reason}; plus {len(extra)} test files the merge queue left failed or unfinished"
    rule = ""
    if queue_only and scope != DOCS:
        lane_plan = queue_only_lane(repo_dir, base_sha, head_sha, scope, tests, also, reason)
        if lane_plan is None:
            scope, tests = FULL, []
            reason = (
                f"{reason}; the {len(also)} test files the merge queue left failed or unfinished "
                f"cannot all run under the {PR_SELECTION_CAP:.0%} pull-request cap, so the full suite runs"
            )
        else:
            tests, reason, rule = lane_plan
            scope = SAMPLE if scope == SAMPLE else IMPACTED
    if scope in (IMPACTED, SAMPLE):
        fitted = fit_argument_limit(tests, TESTS_ARG_MAX_BYTES)
        if fitted is None:
            scope, tests = FULL, []
            reason = f"{reason}; the selection is too long to hand to the test jobs, so the full suite runs"
        elif fitted is not tests:
            tests = fitted
            reason = f"{reason}; test ids widened to their files to fit the argument limit"
    if scope == FULL:
        try:
            web = touches_web(repo_dir, changed_paths(repo_dir, base_sha, head_sha))
        except (OSError, ValueError, RuntimeError):
            web = True
        return full_plan(main_shards, pg_shards, reason, web=web)._replace(
            selector=lane, summary="full suite, 100% of the recorded runtime"
        )
    if scope == DOCS:
        return Plan(DOCS, tests, [], [], False, reason, "markdown", f"markdown lane, {len(tests)} test files")
    try:
        durations = _recorded_durations(repo_dir) if queue_only else json.loads((repo_dir / DURATIONS).read_text())
        main_groups = suite_groups(repo_dir, MAIN_SUITE, tests, durations, main_shards)
        pg_groups = suite_groups(repo_dir, PG_SUITE, tests, durations, pg_shards)
    except (OSError, ValueError, RuntimeError) as error:
        return full_plan(main_shards, pg_shards, f"impacted shard sizing failed: {error}")._replace(selector=lane)
    if queue_only and not durations:
        main_groups, pg_groups = main_groups[:1], pg_groups[:1]
    try:
        web = touches_web(repo_dir, changed_paths(repo_dir, base_sha, head_sha))
    except (OSError, ValueError, RuntimeError) as error:
        if not queue_only:
            return full_plan(main_shards, pg_shards, f"impacted shard sizing failed: {error}")._replace(selector=lane)
        web = True
    ids = sum(1 for entry in tests if is_test_id(entry))
    summary = (
        f"{len(tests) - ids} test files and {ids} test ids, "
        f"~{selection_share(durations, tests):.1%} of the recorded runtime"
    )
    return Plan(scope, tests, main_groups, pg_groups, web, reason, lane, summary, rule)


def in_cq_plus(head_sha: str, percent: int) -> bool:
    return int(hashlib.sha256(f"cq-plus:{head_sha}".encode()).hexdigest(), 16) % 100 < percent


def _percent(value: str) -> int:
    number = int(value)
    if not 0 <= number <= 100:
        raise argparse.ArgumentTypeError(f"{value} is not a percentage between 0 and 100")
    return number


def _positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError(f"{value} is not a positive shard count")
    return number


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Classify a diff into the CI scope it needs.")
    parser.add_argument("--main-shards", type=_positive, required=True)
    parser.add_argument("--pg-shards", type=_positive, required=True)
    parser.add_argument(
        "--impacted", action="store_true", help="allow the impacted lane and the stratified sample (pull requests only)"
    )
    parser.add_argument(
        "--selector",
        default="",
        help="'coverage' selects with scripts/ci/coverage_select.py on a pull request; anything else keeps the impacted lane",
    )
    parser.add_argument(
        "--coverage-map", type=Path, help="gzipped coverage map for --selector coverage; without it only the rules run"
    )
    parser.add_argument(
        "--cq-plus-percent",
        type=_percent,
        default=0,
        help="share of selected-scope heads that also run the full suite in a non-blocking job",
    )
    parser.add_argument(
        "--queue-scope",
        help="merge queue only: 'selected' runs the coverage selector and CQ+; any other value, empty included, plans the full suite",
    )
    parser.add_argument(
        "--sample-hot-scopes",
        action="store_true",
        help="pull requests only: the coverage selector runs a hot scope's close tests and a seeded sample of the rest",
    )
    parser.add_argument(
        "--pr-full-suite",
        default="",
        help="pull requests only: 'queue-only' never plans the full suite and caps the selection; anything else keeps it",
    )
    parser.add_argument(
        "--also-file", type=Path, help="test files to add to an impacted or markdown scope, one per line"
    )
    parser.add_argument(
        "--markdown-reads",
        type=Path,
        help="table from scripts/ci/markdown_reads.py; the markdown lane runs the tests measured reading the changed files",
    )
    parser.add_argument("shas", nargs="*", metavar="SHA", help="<base_sha> <head_sha>; none runs the full suite")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    also = args.also_file.read_text(encoding="utf-8").split() if args.also_file else []
    if len(args.shas) not in (0, 2):
        print("usage: ci_scope.py --main-shards N --pg-shards N [--impacted] [<base_sha> <head_sha>]", file=sys.stderr)
        return 2
    selector = selected_selector(args.selector)
    impacted, cq_plus_percent = args.impacted, args.cq_plus_percent
    if args.queue_scope is not None:
        impacted = queue_selected(args.queue_scope)
        selector = COVERAGE if impacted else IMPACTED
        cq_plus_percent = cq_plus_percent if impacted else 0
    if args.shas:
        result = plan(
            Path.cwd(),
            *args.shas,
            impacted=impacted,
            main_shards=args.main_shards,
            pg_shards=args.pg_shards,
            also=also,
            selector=selector,
            coverage_map=args.coverage_map,
            sample_hot_scopes=args.sample_hot_scopes,
            markdown_reads=args.markdown_reads,
            queue_only=args.impacted and args.queue_scope is None and full_suite_in_queue_only(args.pr_full_suite),
        )
        try:
            docker_build = touches_docker_build(Path.cwd(), changed_paths(Path.cwd(), *args.shas))
        except (OSError, ValueError, RuntimeError):
            docker_build = True
    else:
        result = full_plan(args.main_shards, args.pg_shards, "no diff to classify for this event")
        docker_build = True
    print(f"scope={result.scope}")
    print(f"tests={' '.join(result.tests)}")
    print(f"main_groups={json.dumps(result.main_groups, separators=(',', ':'))}")
    print(f"pg_groups={json.dumps(result.pg_groups, separators=(',', ':'))}")
    print(f"web={'true' if result.web else 'false'}")
    print(f"docker_build={'true' if docker_build else 'false'}")
    print(f"# reason: {result.reason}")
    print(f"# selector: {result.selector}")
    print(f"# selection: {result.summary}")
    if result.rule:
        print(f"# pull-request rule: {result.rule}")
    cq_plus = bool(args.shas) and result.scope in (IMPACTED, SAMPLE) and in_cq_plus(args.shas[1], cq_plus_percent)
    print(f"cq_plus={'true' if cq_plus else 'false'}")
    print(
        f"cq_plus_main_groups={json.dumps(list(range(1, args.main_shards + 1)) if cq_plus else [], separators=(',', ':'))}"
    )
    print(
        f"cq_plus_pg_groups={json.dumps(list(range(1, args.pg_shards + 1)) if cq_plus else [], separators=(',', ':'))}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
