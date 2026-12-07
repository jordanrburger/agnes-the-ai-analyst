#!/usr/bin/env python3
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from scripts.ci.ci_scope import test_area
from scripts.ci.coverage_map import MODULE_SCOPE, is_body_scope, load_map, scope_table, test_id
from scripts.ci.flakiness_score import source_file
from scripts.ci.name_dependents import (
    Names,
    binds_a_literal,
    changed_names,
    dependent_scopes,
    local_aliases,
    top_level_definitions,
)
from scripts.ci.selection_rules import (
    inert_file,
    is_full_trigger,
    load_rules,
    matches_any,
    route_patterns,
    rule_tests,
    section_triggers_full,
)
from scripts.dev.impacted_tests import (
    MAX_FILES_PER_TOKEN,
    SOURCE_ROOTS,
    convention_siblings,
    grep_tests,
    is_test_path,
    run_git,
    search_tokens,
    smoke_tests,
    tree_tests,
)

MAX_REFERENCE_DEPTH = 4
MAX_CHANGED_FILES = 500
FULL_SUITE_ROOTS = ("tests/", "connectors/")
_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


@dataclass
class Change:
    status: str
    path: str
    old_path: str
    old_lines: set[int] = field(default_factory=set)
    new_lines: set[int] = field(default_factory=set)


@dataclass
class Selection:
    tests: set[str] = field(default_factory=set)
    files: set[str] = field(default_factory=set)
    full: list[str] = field(default_factory=list)
    rules: dict[str, list[str]] = field(default_factory=dict)
    uncovered: list[str] = field(default_factory=list)
    fixed: dict[str, set[str]] = field(default_factory=dict)
    hot: dict[str, dict[str, int]] = field(default_factory=dict)
    hot_sample: dict[str, int] = field(default_factory=dict)

    def add_fixed(self, component: str, files: set[str]) -> None:
        self.fixed.setdefault(component, set()).update(files)
        self.files.update(files)

    def selected_args(self) -> list[str]:
        ids = sorted(t for t in self.tests if t.split("::", 1)[0] not in self.files)
        return sorted(self.files) + ids

    def pytest_args(self) -> list[str]:
        if self.full:
            return list(FULL_SUITE_ROOTS)
        return self.selected_args()

    def note(self, path: str, rule: str) -> None:
        self.rules.setdefault(path, [])
        if rule not in self.rules[path]:
            self.rules[path].append(rule)


class Repo:
    def __init__(self, root: Path, base: str, head: str):
        self.root = root
        self.head = head
        self.base = run_git("merge-base", base, head, cwd=root).strip()
        self.head_sha = run_git("rev-parse", head, cwd=root).strip()
        self._sources: dict[tuple[str, str], str | None] = {}
        self._tables: dict[tuple[str, str], list[str] | None] = {}
        self._listing: list[str] | None = None
        self._greps: dict[tuple[tuple[str, ...], tuple[str, ...]], list[str]] = {}

    def show(self, rev: str, path: str) -> str | None:
        key = (rev, path)
        if key not in self._sources:
            result = subprocess.run(
                ["git", "-C", str(self.root), "show", f"{rev}:{path}"], capture_output=True, check=False
            )
            self._sources[key] = result.stdout.decode("utf-8", "replace") if result.returncode == 0 else None
        return self._sources[key]

    def table(self, rev: str, path: str) -> list[str] | None:
        key = (rev, path)
        if key not in self._tables:
            source = self.show(rev, path)
            self._tables[key] = scope_table(source) if source is not None else None
        return self._tables[key]

    def head_files(self) -> list[str]:
        if self._listing is None:
            self._listing = run_git("ls-tree", "-r", "--name-only", self.head, cwd=self.root).splitlines()
        return self._listing

    def test_files_under(self, directory: str) -> set[str]:
        prefix = directory.rstrip("/") + "/" if directory else ""
        return {p for p in self.head_files() if p.startswith(prefix) and is_test_path(p) and in_test_tree(p)}

    def grep_head(self, options: list[str], pathspecs: list[str]) -> list[str]:
        key = (tuple(options), tuple(pathspecs))
        if key not in self._greps:
            result = subprocess.run(
                ["git", "-C", str(self.root), "grep", *options, self.head, "--", *pathspecs],
                capture_output=True,
                text=True,
                check=False,
            )
            if result.returncode not in (0, 1):
                raise RuntimeError(f"git grep failed: {result.stderr.strip()}")
            prefix = f"{self.head}:"
            self._greps[key] = [line.removeprefix(prefix) for line in result.stdout.splitlines()]
        return list(self._greps[key])

    def grep_routes(self, patterns: list[str]) -> set[str]:
        found: set[str] = set()
        for pattern in patterns:
            hits = {
                path
                for path in self.grep_head(["-l", "-E", "-e", pattern], ["tests", "connectors"])
                if is_test_path(path)
            }
            if len(hits) <= MAX_FILES_PER_TOKEN:
                found |= hits
        return found

    def grep_tree(self, token: str, pathspecs: list[str]) -> dict[str, list[int]]:
        hits: dict[str, list[int]] = {}
        for line in self.grep_head(["-n", "-I", "--fixed-strings", "-e", token], pathspecs):
            path, _, remainder = line.partition(":")
            number, _, _ = remainder.partition(":")
            if number.isdigit():
                hits.setdefault(path, []).append(int(number))
        return hits

    def changes(self) -> list[Change]:
        raw = run_git("diff", "--name-status", "-z", "--find-renames", self.base, self.head, cwd=self.root)
        fields = raw.split("\0")
        changes = []
        i = 0
        while i < len(fields) and fields[i]:
            status = fields[i][0]
            if status in "RC":
                old, new = fields[i + 1], fields[i + 2]
                i += 3
            else:
                old = new = fields[i + 1]
                i += 2
            changes.append(Change(status, new, old if status != "A" else ""))
        for change in changes:
            if change.path.endswith(".py") or change.old_path.endswith(".py"):
                self._fill_lines(change)
        return changes

    def _fill_lines(self, change: Change) -> None:
        paths = [p for p in {change.old_path, change.path} if p]
        diff = run_git(
            "diff",
            "-U0",
            "--no-color",
            "--no-ext-diff",
            "--find-renames",
            self.base,
            self.head,
            "--",
            *paths,
            cwd=self.root,
        )
        for line in diff.splitlines():
            match = _HUNK.match(line)
            if not match:
                continue
            old_start, old_count, new_start, new_count = match.groups()
            old_n = 1 if old_count is None else int(old_count)
            new_n = 1 if new_count is None else int(new_count)
            change.old_lines.update(range(int(old_start), int(old_start) + old_n))
            change.new_lines.update(range(int(new_start), int(new_start) + new_n))


def is_python_source(path: str) -> bool:
    return path.endswith(".py") and path.split("/", 1)[0] in SOURCE_ROOTS and not in_test_tree(path)


def in_test_tree(path: str) -> bool:
    return path.startswith("tests/") or "/tests/" in path


def migration_tables(source: str | None) -> set[str]:
    if source is None:
        return set()
    patterns = load_rules()["migration_tables"]
    if any(re.search(pattern, source) for pattern in patterns["unresolved"]):
        return set()
    tables = {
        match.group(1)
        for pattern in [*patterns["operations"], patterns["sql"]]
        for match in re.finditer(pattern, source)
    }
    return tables - set(patterns["ignore"])


def quarantine_entries(source: str | None) -> dict[str, dict]:
    if source is None:
        return {}
    return {entry["test"]: entry for entry in json.loads(source)["entries"]}


def meaningful(source: str | None, lines: set[int]) -> set[int]:
    if source is None:
        return set()
    text = source.splitlines()
    kept = set()
    for number in lines:
        if 1 <= number <= len(text):
            stripped = text[number - 1].strip()
            if stripped and not stripped.startswith("#"):
                kept.add(number)
    return kept


class Selector:
    def __init__(
        self,
        repo: Repo,
        coverage_map: dict | None,
        sample_hot_scopes: bool = False,
        finish_selection: bool = False,
    ):
        self.repo = repo
        self.finish_selection = finish_selection
        self.has_map = coverage_map is not None
        self.map_tests: list[str] = coverage_map["tests"] if coverage_map else []
        self.map_files: dict[str, dict[str, list[int]]] = coverage_map["files"] if coverage_map else {}
        self.sel = Selection()
        self._visited: set[str] = set()
        self.sample_hot_scopes = sample_hot_scopes and self.has_map
        self._seconds: dict[str, float] = {}
        if self.sample_hot_scopes:
            for node, seconds in read_durations(repo.root).items():
                key = test_id(node)
                self._seconds[key] = self._seconds.get(key, 0.0) + seconds
        self._total_seconds = sum(self._seconds.values())
        self._hot: dict[tuple[str, str], list[int]] = {}
        self._is_hot: dict[tuple[str, str], bool] = {}

    def run(self) -> Selection:
        listing = set(self.repo.head_files())
        self.sel.add_fixed("smoke", set(smoke_tests(self.repo.root)))
        self.sel.add_fixed("always-run guards", {p for p in load_rules()["always_run"] if p in listing})
        if self.has_map:
            mapped = {test.split("::", 1)[0] for test in self.map_tests}
            self.sel.add_fixed("unmapped test files", self.repo.test_files_under("") - mapped)
        changes = self.repo.changes()
        if len(changes) > MAX_CHANGED_FILES:
            self.sel.full.append(f"{len(changes)} changed files, over the {MAX_CHANGED_FILES} the selector maps")
            return self.sel
        if any(is_python_source(c.path) or is_python_source(c.old_path) for c in changes):
            guards = load_rules()["whole_tree_guards"]
            self.sel.add_fixed("whole-tree guards", {p for p in guards if p in listing})
            self.sel.tests.update(p for p in guards if "::" in p and p.split("::", 1)[0] in listing)
        for change in changes:
            self.select_rules(change)
            self.select_change(change)
        finishing = self.finish_selection or not self.sel.full
        if self._hot and finishing:
            self.select_hot_scopes()
        if finishing:
            self.hold_back_migration_only_tests(changes)
        return self.sel

    def hold_back_migration_only_tests(self, changes: list[Change]) -> None:
        rules = load_rules()["migration_only_tests"]
        touched = [p for c in changes for p in (c.path, c.old_path) if p]
        if any(matches_any(path, rules["triggers"]) for path in touched):
            return
        for node in rules["tests"]:
            path = node.split("::", 1)[0]
            self.sel.tests.discard(node)
            if path not in self.sel.files:
                continue
            source = self.repo.show(self.repo.head, path)
            if source is None:
                continue
            others = {
                f"{path}::{item.name}"
                for item in ast.parse(source).body
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                and item.name.startswith(("test", "Test"))
                and f"{path}::{item.name}" not in rules["tests"]
            }
            self.sel.files.discard(path)
            self.sel.tests.update(others)
            self.sel.note(path, f"{node.split('::', 1)[1]} held back: no migration changed")

    def select_rules(self, change: Change) -> None:
        paths = [p for p in {change.path, change.old_path} if p]
        for name, tests in rule_tests(self.repo.head_files(), paths).items():
            self.sel.files.update(tests)
            self.sel.note(change.path, f"rule {name}: {len(tests)} test files")
        if change.path.endswith(".py") and not in_test_tree(change.path):
            old_source = self.repo.show(self.repo.base, change.old_path) if change.old_path else None
            patterns = route_patterns(
                change.path,
                self.repo.show(self.repo.head, change.path),
                change.new_lines,
                old_source,
                change.old_lines,
            )
            routes = self.repo.grep_routes(patterns)
            if routes:
                self.sel.files.update(routes)
                self.sel.note(change.path, f"route URLs called by {len(routes)} test files")

    def add_scope(self, path: str, scope: str, sample: bool = True) -> None:
        ids = self.map_files[path].get(scope, ())
        if sample and self.sample_hot_scopes and self.hot(path, scope, ids):
            self._hot[(path, scope)] = list(ids)
            return
        self.sel.tests.update(self.map_tests[i] for i in ids)

    def hot(self, path: str, scope: str, ids: list[int]) -> bool:
        key = (path, scope)
        if key not in self._is_hot:
            rules = load_rules()["hot_scopes"]
            seconds = sum(self._seconds.get(self.map_tests[i], 0.0) for i in ids)
            self._is_hot[key] = len(ids) > rules["min_test_share"] * len(self.map_tests) or (
                self._total_seconds > 0 and seconds > rules["min_runtime_share"] * self._total_seconds
            )
        return self._is_hot[key]

    def footprints(self) -> list[int]:
        counts = [0] * len(self.map_tests)
        for scopes in self.map_files.values():
            for ids in scopes.values():
                for i in ids:
                    counts[i] += 1
        return counts

    def select_hot_scopes(self) -> None:
        rules = load_rules()["hot_scopes"]
        footprint = self.footprints()
        rest: set[str] = set()
        named: dict[str, set[str]] = {}
        for (path, scope), ids in sorted(self._hot.items()):
            if path not in named:
                named[path] = self.named_tests(path)
            near = named[path] | self.tests_naming(scope.rsplit(".", 1)[-1])
            close = {
                self.map_tests[i]
                for i in ids
                if footprint[i] <= rules["close_footprint"] or self.map_tests[i].split("::", 1)[0] in near
            }
            self.sel.tests.update(close)
            rest.update(self.map_tests[i] for i in ids)
            self.sel.hot[f"{path}::{scope}"] = {"covering": len(ids), "close": len(close)}
            self.sel.note(path, f"hot scope {scope}: {len(close)} of {len(ids)} covering tests are close to it")
        rest = {t for t in rest if t not in self.sel.tests and t.split("::", 1)[0] not in self.sel.files}
        sample = self.sample(rest, rules["sample_share"])
        self.sel.tests.update(sample)
        self.sel.hot_sample = {"pool": len(rest), "sampled": len(sample)}

    def tests_naming(self, name: str) -> set[str]:
        hits = {
            path
            for path in self.repo.grep_tree(name, ["tests", "connectors"])
            if is_test_path(path) and in_test_tree(path)
        }
        return hits if len(hits) <= MAX_FILES_PER_TOKEN else set()

    def sample(self, tests: set[str], share: float) -> set[str]:
        areas: dict[str, list[str]] = {}
        for test in tests:
            areas.setdefault(test_area(test.split("::", 1)[0]), []).append(test)
        chosen: set[str] = set()
        for members in areas.values():
            ranked = sorted(members, key=lambda t: hashlib.sha256(f"{self.repo.head_sha}:{t}".encode()).hexdigest())
            weights = [self._seconds.get(t, 0.0) for t in ranked]
            total = sum(weights)
            if total <= 0:
                weights, total = [1.0] * len(ranked), float(len(ranked))
            spent = 0.0
            for test, weight in zip(ranked, weights, strict=True):
                chosen.add(test)
                spent += weight
                if spent >= share * total:
                    break
        return chosen

    def add_whole_file(self, path: str, rule: str) -> None:
        for scope in self.map_files.get(path, {}):
            self.add_scope(path, scope, sample=False)
        self.sel.note(path, rule)

    def named_tests(self, path: str, extra_tokens: tuple[str, ...] = ()) -> set[str]:
        root = self.repo.root
        return (
            grep_tests(root, [*search_tokens(path), *extra_tokens])
            | convention_siblings(root, path)
            | tree_tests(root, path)
        )

    def add_named(self, path: str, extra_tokens: tuple[str, ...] = ()) -> set[str]:
        found = self.named_tests(path, extra_tokens)
        if found:
            self.sel.files.update(found)
            self.sel.note(path, "named-by-tests")
        return found

    def select_change(self, change: Change) -> None:
        path = change.path
        if is_full_trigger(path) or (change.old_path and is_full_trigger(change.old_path)):
            self.sel.full.append(f"{path}: a file every test depends on")
            return
        if inert_file(path):
            self.sel.note(path, "data only its path rule reads")
            return
        manifest = section_triggers_full(
            path,
            self.repo.show(self.repo.base, change.old_path or path),
            self.repo.show(self.repo.head, path),
        )
        if manifest is not None:
            if manifest:
                self.sel.full.append(f"{path}: a section every test depends on changed")
            else:
                self.sel.note(path, "manifest sections no test depends on changed")
            return
        if path.startswith("migrations/"):
            self.select_migration(change)
            self.sel.files.update(p for p in self.repo.test_files_under("") if "migration" in PurePosixPath(p).name)
            self.add_named(path)
            return
        if path.endswith(".py") and in_test_tree(path) and not is_test_path(path):
            self.select_test_support(change)
            return
        if is_test_path(path) and in_test_tree(path):
            if change.status != "D":
                self.sel.files.add(path)
                self.sel.note(path, "changed-test")
            return
        if path.endswith(".py") or change.old_path.endswith(".py"):
            self.select_python(change)
            if path in load_rules()["pg_tier"]["magnets"]:
                self.add_pg_tier(path, "merge-magnet")
            return
        self.select_other(change)

    def select_migration(self, change: Change) -> None:
        path = change.path
        tables = migration_tables(self.repo.show(self.repo.head, path)) | migration_tables(
            self.repo.show(self.repo.base, change.old_path) if change.old_path else None
        )
        if not path.endswith(".py"):
            self.sel.note(path, "migration bookkeeping: the schema rule and the migration tests")
            return
        if change.status not in "AM" or not path.startswith(load_rules()["migration_tables"]["versions"]) or not tables:
            self.add_pg_tier(path, "migration")
            return
        for table in sorted(tables):
            hits = {
                test
                for test in self.repo.grep_tree(table, ["tests", "connectors"])
                if is_test_path(test) and in_test_tree(test)
            }
            self.sel.files.update(hits)
            self.sel.files.update(
                test
                for test in self.repo.test_files_under(load_rules()["pg_tier"]["tests"])
                if table in PurePosixPath(test).name
            )
        self.add_python_references(
            path,
            [f"{quote}{table}{quote}" for table in sorted(tables) for quote in "\"'"],
            literal_bindings_only=True,
            skip=tuple(load_rules()["migration_tables"]["skip_sources"]),
        )
        self.sel.note(path, f"migration: tests naming and code using {len(tables)} table(s)")

    def add_pg_tier(self, path: str, rule: str) -> None:
        self.sel.files.update(self.repo.test_files_under(load_rules()["pg_tier"]["tests"]))
        self.sel.note(path, f"{rule}: full PG tier")

    def select_test_support(self, change: Change) -> None:
        path = change.path
        directory = str(PurePosixPath(path).parent)
        if PurePosixPath(path).name == "conftest.py":
            self.sel.files.update(self.repo.test_files_under(directory))
            self.sel.note(path, "conftest: every test under its directory")
            return
        module = path[: -len(".py")].replace("/", ".")
        package, _, leaf = module.rpartition(".")
        if not self.add_named(path, (module, f"{package} import {leaf}", f"import {leaf}")):
            self.sel.files.update(self.repo.test_files_under(directory))
            self.sel.note(path, "test helper no test names: its directory")

    def select_python(self, change: Change) -> None:
        old_path = change.old_path or change.path
        entry = self.map_files.get(old_path)
        if entry is None:
            self.sel.note(change.path, "not in map")
            self.add_named(change.path)
            return
        if change.status in "DRC" or not change.path.endswith(".py"):
            self.add_whole_file(old_path, f"{'deleted' if change.status == 'D' else 'renamed'}: every covering test")
            self.add_named(old_path)
            if change.path != old_path:
                self.add_named(change.path)
            return
        hit = self.changed_scopes(change)
        if hit is None:
            self.add_whole_file(old_path, "unparsable: every covering test")
            self.add_named(change.path)
            return
        wide = {scope for scope in hit if is_body_scope(scope) or scope not in entry}
        for scope in sorted(hit - wide):
            if entry[scope]:
                self.add_scope(old_path, scope)
            else:
                self.sel.uncovered.append(f"{change.path}::{scope}")
        if wide:
            repo = self.repo
            sides = [
                (repo.show(rev, path), repo.table(rev, path), lines)
                for rev, path, lines in (
                    (repo.base, change.old_path, change.old_lines),
                    (repo.head, change.path, change.new_lines),
                )
                if path and lines
            ]
            self.add_dependents(change.path, sides, wide, "module or class body changed, or a scope newer than the map")
            self.add_named(change.path)
        self.sel.note(change.path, f"covering tests of {len(hit)} changed scope(s)")

    def add_dependents(
        self, path: str, sides: list[tuple[str | None, list[str] | None, set[int]]], wide: set[str], rule: str
    ) -> None:
        names = Names()
        for source, table, lines in sides:
            if source is None or table is None:
                self.add_whole_file(path, f"{rule}: every covering test")
                return
            kept = {n for n in meaningful(source, lines) if (table[n] if n < len(table) else MODULE_SCOPE) in wide}
            found = changed_names(source, table, kept, load_rules()["pure_calls"])
            if found is None:
                self.add_whole_file(path, f"{rule}: every covering test")
                return
            names.module |= found.module
            names.members |= found.members
            names.whole |= found.whole
        self.add_tests_naming(path, names.module)
        closure = self.add_name_users(path, names)
        if closure is None:
            self.add_whole_file(path, f"{rule}: every covering test")
            return
        self.sel.note(path, f"{rule}: covering tests of the scopes using the changed names")
        exported = closure.module & top_level_definitions(self.repo.show(self.repo.head, path) or "")
        if exported:
            self.add_importer_users(path, exported)

    def add_name_users(self, path: str, names: Names, qualified: bool = False) -> Names | None:
        source = self.repo.show(self.repo.head, path)
        entry = self.map_files.get(path)
        if source is None or entry is None:
            return None
        found = dependent_scopes(source, names, load_rules()["pure_calls"], qualified)
        if found is None:
            return None
        scopes, closure = found
        for scope in scopes:
            if scope in entry:
                self.add_scope(path, scope)
        return closure

    def add_tests_naming(self, path: str, names: set[str]) -> None:
        for name in sorted(names):
            hits = self.tests_naming(name)
            if hits:
                self.sel.files.update(hits)
                self.sel.note(path, f"tests naming the changed {name}")

    def add_importer_users(self, path: str, exported: set[str]) -> None:
        module = path[: -len(".py")].replace("/", ".").removesuffix(".__init__")
        package, _, leaf = module.rpartition(".")
        pathspecs = [f"{root}/*.py" for root in SOURCE_ROOTS]
        importers: set[str] = set()
        for token in (module, f"{package} import {leaf}"):
            hits = self.repo.grep_tree(token, pathspecs)
            if len(hits) > MAX_FILES_PER_TOKEN:
                return
            importers.update(hits)
        for importer in sorted(importers):
            if importer == path or in_test_tree(importer) or importer not in self.map_files:
                continue
            aliases = local_aliases(self.repo.show(self.repo.head, importer) or "", module, exported)
            if self.add_name_users(importer, Names(module=exported | aliases), qualified=True) is None:
                self.add_whole_file(importer, f"uses names {path} changed at import time: every covering test")
            self.sel.note(path, f"imported by {importer}")

    def changed_scopes(self, change: Change) -> set[str] | None:
        repo = self.repo
        hit: set[str] = set()
        sides = ((repo.base, change.old_path, change.old_lines), (repo.head, change.path, change.new_lines))
        for rev, path, lines in sides:
            if not path or not lines:
                continue
            table = repo.table(rev, path)
            if table is None:
                return None
            for number in meaningful(repo.show(rev, path), lines):
                hit.add(table[number] if number < len(table) else MODULE_SCOPE)
        return hit

    def select_other(self, change: Change) -> None:
        path = change.path
        name = PurePosixPath(path).name
        suffix = PurePosixPath(path).suffix.lower()
        if path.startswith(".github/"):
            self.add_named(path)
            self.sel.note(path, "workflow: smoke")
            return
        if in_test_tree(path):
            self.select_test_data(change)
            return
        rules = load_rules()
        docs = rules["docs"]
        frontend = tuple(rules["frontend_trees"])
        if suffix in docs["suffixes"] or path.startswith(tuple(docs["trees"])):
            self.add_named(path)
            self.add_change_helper_users(change)
            self.sel.note(path, "docs")
            return
        if (
            suffix not in rules["known_files"]["suffixes"]
            and name not in rules["known_files"]["names"]
            and not path.startswith(tuple(rules["infra_trees"]) + frontend)
        ):
            self.sel.full.append(f"{path}: unknown file type")
            return
        self.add_named(path)
        self.add_change_helper_users(change)
        roots = load_rules()["reference_roots"]
        if path.startswith((roots["templates"], roots["static"])):
            self.follow_references(path, 0)
        elif not path.startswith(frontend):
            self.add_python_references(path, [path, name])

    def select_test_data(self, change: Change) -> None:
        tree_data = load_rules()["test_tree_data"]
        for path in dict.fromkeys(p for p in (change.path, change.old_path) if p):
            directory = str(PurePosixPath(path).parent)
            named = self.add_named(path)
            if directory in tree_data["harness_roots"]:
                self.sel.note(change.path, "harness file in a test-tree root: the tests that name it")
                continue
            helpers = self.add_helper_users(path, change.path)
            if not named or helpers:
                self.sel.files.update(self.repo.test_files_under(directory))
                self.sel.note(change.path, "test data no test names alone: tests in its directory")
        if tree_data["quarantine_file"] in (change.path, change.old_path):
            self.select_quarantine_entries(change)

    def add_change_helper_users(self, change: Change) -> None:
        for path in dict.fromkeys(p for p in (change.path, change.old_path) if p):
            self.add_helper_users(path, change.path)

    def add_helper_users(self, path: str, noted: str = "") -> set[str]:
        helpers = self.helpers_naming(path)
        for helper in sorted(helpers):
            self.select_test_support(Change("M", helper, helper))
            self.sel.note(noted or path, f"loaded by {helper}")
        return helpers

    def helpers_naming(self, path: str) -> set[str]:
        found: set[str] = set()
        for token in dict.fromkeys((path, PurePosixPath(path).name)):
            hits = {
                hit
                for hit in self.repo.grep_tree(token, ["tests", "connectors"])
                if hit.endswith(".py") and in_test_tree(hit) and not is_test_path(hit) and hit != path
            }
            if len(hits) <= MAX_FILES_PER_TOKEN:
                found |= hits
        return found

    def select_quarantine_entries(self, change: Change) -> None:
        sides = []
        for rev, path in ((self.repo.base, change.old_path), (self.repo.head, change.path)):
            source = self.repo.show(rev, path) if path else None
            try:
                sides.append(quarantine_entries(source))
            except (ValueError, TypeError, KeyError, AttributeError):
                self.sel.full.append(f"{path}: unparsable quarantine file, which every gating run loads")
                return
        before, after = sides
        changed = {test for test in before.keys() | after.keys() if before.get(test) != after.get(test)}
        listing = set(self.repo.head_files())
        files = {
            file
            for file in (source_file(test) for test in changed)
            if file in listing and is_test_path(file) and in_test_tree(file)
        }
        self.sel.files.update(files)
        self.sel.note(change.path, f"quarantine entries added, removed or changed: {len(files)} test files")

    def follow_references(self, path: str, depth: int) -> None:
        if path in self._visited or depth > MAX_REFERENCE_DEPTH:
            return
        self._visited.add(path)
        roots = load_rules()["reference_roots"]
        templates, static = roots["templates"], roots["static"]
        root = templates if path.startswith(templates) else static
        relative = path[len(root) :]
        quoted = [f'"{relative}"', f"'{relative}'"]
        if root == static:
            quoted.append(f"/static/{relative}")
        if root == static and depth:
            self.add_named(path)
        for token in quoted:
            for referrer in self.repo.grep_tree(token, [templates, static]):
                if referrer == path:
                    continue
                if root == static and referrer.startswith(templates):
                    self.sel.note(path, f"linked from {referrer}, whose rendering does not read it")
                    continue
                self.sel.note(path, f"referenced by {referrer}")
                self.follow_references(referrer, depth + 1)
        if root == static:
            siblings = self.repo.grep_tree(PurePosixPath(relative).name, [static])
            if len(siblings) <= MAX_FILES_PER_TOKEN:
                for referrer in siblings:
                    if referrer != path and referrer.endswith((".js", ".mjs", ".css")):
                        self.follow_references(referrer, depth + 1)
        self.add_python_references(path, quoted)

    def add_python_references(
        self, path: str, tokens: list[str], literal_bindings_only: bool = False, skip: tuple[str, ...] = ()
    ) -> None:
        pathspecs = [f"{root}/*.py" for root in SOURCE_ROOTS]
        for token in tokens:
            hits = self.repo.grep_tree(token, pathspecs)
            if not hits or len(hits) > MAX_FILES_PER_TOKEN:
                continue
            for source, lines in hits.items():
                if in_test_tree(source) or source in skip:
                    continue
                entry = self.map_files.get(source)
                table = self.repo.table(self.repo.head, source)
                if entry is None or table is None:
                    continue
                source_text = self.repo.show(self.repo.head, source) or ""
                if literal_bindings_only:
                    lines = [
                        n
                        for n in lines
                        if not is_body_scope(table[n] if n < len(table) else MODULE_SCOPE)
                        or binds_a_literal(source_text, table, n)
                    ]
                scopes = {table[n] if n < len(table) else MODULE_SCOPE for n in lines}
                wide = {s for s in scopes if is_body_scope(s) or s not in entry}
                for scope in scopes - wide:
                    self.add_scope(source, scope)
                if wide:
                    sides = [(source_text, table, set(lines))]
                    self.add_dependents(source, sides, wide, f"references {path} outside a function")
                self.sel.note(path, f"used by {source}")


def read_durations(root: Path) -> dict[str, float]:
    try:
        raw = json.loads((root / ".test_durations").read_text())
    except (OSError, ValueError):
        return {}
    return {k: float(v) for k, v in raw.items() if isinstance(v, (int, float))}


def estimate_seconds(selection: Selection, durations: dict[str, float]) -> float:
    return sum(
        seconds
        for node, seconds in durations.items()
        if node.split("::", 1)[0] in selection.files or test_id(node) in selection.tests
    )


def report(selection: Selection, coverage_map: dict | None, durations: dict[str, float]) -> dict:
    total = sum(durations.values())
    seconds = total if selection.full else estimate_seconds(selection, durations)
    files = selection.files | {t.split("::", 1)[0] for t in selection.tests}
    map_info = None
    if coverage_map is not None:
        created = datetime.fromisoformat(coverage_map["created"])
        map_info = {
            "commit": coverage_map.get("commit", ""),
            "created": coverage_map["created"],
            "age_days": round((datetime.now(UTC) - created).total_seconds() / 86400, 1),
        }
    return {
        "map": map_info,
        "full": selection.full,
        "selected_test_ids": len(selection.tests),
        "selected_files": len(files),
        "estimated_seconds": round(seconds, 1),
        "estimated_share": round(seconds / total, 4) if total else None,
        "fixed_components": {
            name: {
                "files": len(files),
                "estimated_share": round(estimate_seconds(Selection(files=files), durations) / total, 4)
                if total
                else None,
            }
            for name, files in sorted(selection.fixed.items())
        },
        "uncovered_changed_scopes": sorted(selection.uncovered),
        "hot_scopes": selection.hot,
        "hot_scope_sample": selection.hot_sample,
        "rules": selection.rules,
        "files": sorted(files),
        "tests": sorted(selection.tests),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Offline coverage-based test selection: print what a diff would run. Nothing in CI gates on it."
    )
    parser.add_argument(
        "--map",
        type=Path,
        help="Gzipped JSON map from coverage_map.py. Without one only the rule layer runs.",
    )
    parser.add_argument("--base", required=True, help="Base revision; the merge base with --head is diffed.")
    parser.add_argument("--head", required=True, help="Head revision.")
    parser.add_argument("--repo", type=Path, default=Path(), help="Repository root (default: the current directory).")
    parser.add_argument("--out", type=Path, help="Write the full result as JSON here.")
    parser.add_argument("--print-files", action="store_true", help="Print the selected test files, one per line.")
    parser.add_argument(
        "--print-pytest-args",
        action="store_true",
        help="Print what to hand pytest, one per line: whole files where a rule selects the file, test ids otherwise.",
    )
    parser.add_argument(
        "--sample-hot-scopes",
        action="store_true",
        help="Pull-request lane: for a changed scope most of the suite executes, run the tests close to it and a "
        "seeded sample of the rest instead of every covering test.",
    )
    args = parser.parse_args(argv)

    root = args.repo.resolve()
    try:
        coverage_map = load_map(args.map) if args.map else None
        if coverage_map is None:
            print("coverage_select: no coverage map, selecting with the rule layer only", file=sys.stderr)
        repo = Repo(root, args.base, args.head)
        selection = Selector(repo, coverage_map, args.sample_hot_scopes).run()
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"coverage_select: {exc}", file=sys.stderr)
        return 2
    result = report(selection, coverage_map, read_durations(root))
    if args.out:
        args.out.write_text(json.dumps(result, indent=1))
    if args.print_files:
        print("\n".join(sorted(repo.test_files_under("")) if selection.full else result["files"]))
    if args.print_pytest_args:
        print("\n".join(selection.pytest_args()))
    print(
        f"coverage_select: {'FULL' if result['full'] else str(result['selected_files']) + ' files'}, "
        f"{result['selected_test_ids']} test ids, ~{result['estimated_seconds'] / 60:.0f} min summed",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
