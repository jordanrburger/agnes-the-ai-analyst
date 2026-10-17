#!/usr/bin/env python3
"""Shadow coverage-based test selection: what a diff would run, and whether it covers the tests that failed."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from scripts.ci.coverage_map import MODULE_SCOPE, is_body_scope, load_map, scope_table, test_id
from scripts.dev.impacted_tests import (
    MAX_FILES_PER_TOKEN,
    MERGE_MAGNETS,
    SOURCE_ROOTS,
    convention_siblings,
    grep_tests,
    is_test_path,
    run_git,
    search_tokens,
    smoke_tests,
    tree_tests,
)

FULL_SUITE_PATHS = frozenset({"conftest.py", "tests/conftest.py", "pytest.ini", "pyproject.toml", "uv.lock"})
PG_TIER_MAGNETS = MERGE_MAGNETS - FULL_SUITE_PATHS
PG_TIER = "tests/db_pg/"
TEMPLATES = "app/web/templates/"
STATIC = "app/web/static/"
DOC_SUFFIXES = frozenset({".md", ".rst", ".txt"})
DOC_TREES = ("docs/", "dev_docs/", "changelog.d/", ".claude/")
KNOWN_SUFFIXES = frozenset(
    {
        ".html",
        ".jinja",
        ".j2",
        ".js",
        ".mjs",
        ".cjs",
        ".ts",
        ".tsx",
        ".jsx",
        ".css",
        ".scss",
        ".svg",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".woff",
        ".woff2",
        ".ttf",
        ".json",
        ".jsonl",
        ".yaml",
        ".yml",
        ".toml",
        ".cfg",
        ".ini",
        ".lock",
        ".csv",
        ".sql",
        ".sh",
        ".ps1",
        ".tla",
        ".dsl",
        ".tf",
        ".hcl",
        ".xml",
        ".example",
        ".tmpl",
        ".conf",
        ".pdf",
    }
)
KNOWN_NAMES = frozenset(
    {
        "Dockerfile",
        "Caddyfile",
        "Makefile",
        "LICENSE",
        "HEAD",
        "CODEOWNERS",
        ".gitignore",
        ".dockerignore",
        ".gitattributes",
    }
)
FRONTEND_TREES = ("web/",)
INFRA_TREES = ("infra/", "deploy/", "formal/", "config/", "docker-compose", "Dockerfile")
MAX_REFERENCE_DEPTH = 4
STALE_MAP_DAYS = 14
MAX_CHANGED_FILES = 500
SOURCE_SCAN_PATTERN = r'rglob\(|ast\.parse\(|os\.walk\(|glob\("\*\*'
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

    def add_fixed(self, component: str, files: set[str]) -> None:
        self.fixed.setdefault(component, set()).update(files)
        self.files.update(files)

    def caught_by(self, failed: str) -> list[str]:
        path = failed.split("::", 1)[0]
        found = [name for name, files in sorted(self.fixed.items()) if path in files]
        if test_id(failed) in self.tests:
            found.append("coverage")
        if path in self.files and not any(path in files for files in self.fixed.values()):
            found.append("diff rules")
        return found

    def pytest_args(self) -> list[str]:
        ids = sorted(t for t in self.tests if t.split("::", 1)[0] not in self.files)
        return sorted(self.files) + ids

    def note(self, path: str, rule: str) -> None:
        self.rules.setdefault(path, [])
        if rule not in self.rules[path]:
            self.rules[path].append(rule)


class Repo:
    def __init__(self, root: Path, base: str, head: str):
        self.root = root
        self.head = head
        self.base = run_git("merge-base", base, head, cwd=root).strip()
        self._sources: dict[tuple[str, str], str | None] = {}
        self._tables: dict[tuple[str, str], list[str] | None] = {}
        self._listing: list[str] | None = None

    def show(self, rev: str | None, path: str) -> str | None:
        key = (rev or "", path)
        if key not in self._sources and rev is None:
            try:
                self._sources[key] = (self.root / path).read_text(encoding="utf-8", errors="replace")
            except OSError:
                self._sources[key] = None
        if key not in self._sources:
            result = subprocess.run(
                ["git", "-C", str(self.root), "show", f"{rev}:{path}"], capture_output=True, check=False
            )
            self._sources[key] = result.stdout.decode("utf-8", "replace") if result.returncode == 0 else None
        return self._sources[key]

    def table(self, rev: str | None, path: str) -> list[str] | None:
        key = (rev or "", path)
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

    def source_scanners(self) -> set[str]:
        result = subprocess.run(
            [
                "git",
                "-C",
                str(self.root),
                "grep",
                "-l",
                "-E",
                SOURCE_SCAN_PATTERN,
                "--",
                "tests/*.py",
                "connectors/*.py",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode not in (0, 1):
            raise RuntimeError(f"git grep failed: {result.stderr.strip()}")
        return {path for path in result.stdout.splitlines() if is_test_path(path)}

    def grep_tree(self, token: str, pathspecs: list[str]) -> dict[str, list[int]]:
        result = subprocess.run(
            [
                "git",
                "-C",
                str(self.root),
                "grep",
                "-n",
                "-I",
                "--fixed-strings",
                "-e",
                token,
                "--",
                *pathspecs,
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode not in (0, 1):
            raise RuntimeError(f"git grep failed: {result.stderr.strip()}")
        hits: dict[str, list[int]] = {}
        for line in result.stdout.splitlines():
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
    def __init__(self, repo: Repo, coverage_map: dict):
        self.repo = repo
        self.map_tests: list[str] = coverage_map["tests"]
        self.map_files: dict[str, dict[str, list[int]]] = coverage_map["files"]
        self.sel = Selection()
        self._visited: set[str] = set()

    def run(self) -> Selection:
        self.sel.add_fixed("smoke", set(smoke_tests(self.repo.root)))
        mapped = {test.split("::", 1)[0] for test in self.map_tests}
        self.sel.add_fixed("unmapped test files", self.repo.test_files_under("") - mapped)
        changes = self.repo.changes()
        if len(changes) > MAX_CHANGED_FILES:
            self.sel.full.append(f"{len(changes)} changed files, over the {MAX_CHANGED_FILES} the selector maps")
            return self.sel
        if any(is_python_source(c.path) or is_python_source(c.old_path) for c in changes):
            self.sel.add_fixed("source scanners", self.repo.source_scanners())
        for change in changes:
            self.select_change(change)
        return self.sel

    def add_scope(self, path: str, scope: str) -> None:
        self.sel.tests.update(self.map_tests[i] for i in self.map_files[path].get(scope, ()))

    def add_whole_file(self, path: str, rule: str) -> None:
        for scope in self.map_files.get(path, {}):
            self.add_scope(path, scope)
        self.sel.note(path, rule)

    def add_named(self, path: str, extra_tokens: tuple[str, ...] = ()) -> None:
        root = self.repo.root
        found = (
            grep_tests(root, [*search_tokens(path), *extra_tokens])
            | convention_siblings(root, path)
            | tree_tests(root, path)
        )
        if found:
            self.sel.files.update(found)
            self.sel.note(path, "named-by-tests")

    def select_change(self, change: Change) -> None:
        path = change.path
        if path in FULL_SUITE_PATHS or change.old_path in FULL_SUITE_PATHS:
            self.sel.full.append(f"{path}: test infrastructure or dependency manifest")
            return
        if path.startswith("migrations/"):
            self.add_pg_tier(path, "migration")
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
            if path in PG_TIER_MAGNETS:
                self.add_pg_tier(path, "merge-magnet")
            return
        self.select_other(change)

    def add_pg_tier(self, path: str, rule: str) -> None:
        self.sel.files.update(self.repo.test_files_under(PG_TIER))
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
        before = len(self.sel.files)
        self.add_named(path, (module, f"{package} import {leaf}", f"import {leaf}"))
        if len(self.sel.files) == before:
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
        if hit is None or any(is_body_scope(s) for s in hit) or any(s not in entry for s in hit):
            reason = "unparsable" if hit is None else "module or class body changed, or a scope newer than the map"
            self.add_whole_file(old_path, f"{reason}: every covering test")
            self.add_named(change.path)
            return
        for scope in sorted(hit):
            if entry[scope]:
                self.add_scope(old_path, scope)
            else:
                self.sel.uncovered.append(f"{change.path}::{scope}")
        self.sel.note(change.path, f"covering tests of {len(hit)} changed scope(s)")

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
            self.sel.files.update(self.repo.test_files_under(str(PurePosixPath(path).parent)))
            self.sel.note(path, "test data: tests in its directory")
            self.add_named(path)
            return
        if suffix in DOC_SUFFIXES or path.startswith(DOC_TREES):
            self.add_named(path)
            self.sel.note(path, "docs")
            return
        if (
            suffix not in KNOWN_SUFFIXES
            and name not in KNOWN_NAMES
            and not path.startswith(INFRA_TREES + FRONTEND_TREES)
        ):
            self.sel.full.append(f"{path}: unknown file type")
            return
        self.add_named(path)
        if path.startswith((TEMPLATES, STATIC)):
            self.follow_references(path, 0)
        elif not path.startswith(FRONTEND_TREES):
            self.add_python_references(path, [path, name])

    def follow_references(self, path: str, depth: int) -> None:
        if path in self._visited or depth > MAX_REFERENCE_DEPTH:
            return
        self._visited.add(path)
        root = TEMPLATES if path.startswith(TEMPLATES) else STATIC
        relative = path[len(root) :]
        quoted = [f'"{relative}"', f"'{relative}'"]
        if root == STATIC:
            quoted.append(f"/static/{relative}")
        for token in quoted:
            for referrer in self.repo.grep_tree(token, [TEMPLATES, STATIC]):
                if referrer != path:
                    self.sel.note(path, f"referenced by {referrer}")
                    self.follow_references(referrer, depth + 1)
        if root == STATIC:
            siblings = self.repo.grep_tree(PurePosixPath(relative).name, [STATIC])
            if len(siblings) <= MAX_FILES_PER_TOKEN:
                for referrer in siblings:
                    if referrer != path and referrer.endswith((".js", ".mjs", ".css")):
                        self.follow_references(referrer, depth + 1)
        self.add_python_references(path, quoted)

    def add_python_references(self, path: str, tokens: list[str]) -> None:
        pathspecs = [f"{root}/*.py" for root in SOURCE_ROOTS]
        for token in tokens:
            hits = self.repo.grep_tree(token, pathspecs)
            if not hits or len(hits) > MAX_FILES_PER_TOKEN:
                continue
            for source, lines in hits.items():
                if in_test_tree(source):
                    continue
                entry = self.map_files.get(source)
                table = self.repo.table(None, source)
                if entry is None or table is None:
                    continue
                scopes = {table[n] if n < len(table) else MODULE_SCOPE for n in lines}
                if any(is_body_scope(s) or s not in entry for s in scopes):
                    self.add_whole_file(source, f"references {path} outside a function: every covering test")
                else:
                    for scope in scopes:
                        self.add_scope(source, scope)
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


def recall(selection: Selection, junit_dir: Path | None) -> dict:
    if junit_dir is None or not junit_dir.is_dir():
        return {"reports": 0, "failed": [], "missed": []}
    from scripts.ci.annotate_test_failures import read_failures

    reports = sorted(junit_dir.rglob("*.xml"))
    failed = sorted({f.test_id for report in reports for f in read_failures(report)})
    missed = [
        t
        for t in failed
        if not selection.full and t.split("::", 1)[0] not in selection.files and test_id(t) not in selection.tests
    ]
    return {"reports": len(reports), "failed": failed, "missed": missed}


def report(selection: Selection, coverage_map: dict, durations: dict[str, float], outcome: dict, actual: dict) -> dict:
    created = datetime.fromisoformat(coverage_map["created"])
    total = sum(durations.values())
    seconds = total if selection.full else estimate_seconds(selection, durations)
    files = selection.files | {t.split("::", 1)[0] for t in selection.tests}
    return {
        "map": {
            "commit": coverage_map.get("commit", ""),
            "created": coverage_map["created"],
            "age_days": round((datetime.now(UTC) - created).total_seconds() / 86400, 1),
        },
        "full": selection.full,
        "selected_test_ids": len(selection.tests),
        "selected_files": len(files),
        "estimated_seconds": round(seconds, 1),
        "estimated_share": round(seconds / total, 4) if total else None,
        "actual": actual,
        "failed": outcome["failed"],
        "missed": outcome["missed"],
        "junit_reports": outcome["reports"],
        "fixed_components": {
            name: {
                "files": len(files),
                "estimated_share": round(estimate_seconds(Selection(files=files), durations) / total, 4)
                if total
                else None,
            }
            for name, files in sorted(selection.fixed.items())
        },
        "caught_by": {failed: selection.caught_by(failed) for failed in outcome["failed"]},
        "uncovered_changed_scopes": sorted(selection.uncovered),
        "rules": selection.rules,
        "files": sorted(files),
        "tests": sorted(selection.tests),
    }


def summary_markdown(result: dict) -> str:
    stale = " (stale)" if result["map"]["age_days"] > STALE_MAP_DAYS else ""
    verdict = (
        "n/a, no failing test"
        if not result["failed"]
        else ("all selected" if not result["missed"] else f"{len(result['missed'])} MISSED")
    )
    share = result["estimated_share"]
    lines = [
        "## Coverage selection (shadow, does not gate)",
        "",
        "| | |",
        "|---|---|",
        f"| Map | `{result['map']['commit'][:10]}`, {result['map']['age_days']} days old{stale} |",
        f"| Would run | {'FULL SUITE: ' + '; '.join(result['full']) if result['full'] else str(result['selected_files']) + ' files, ' + str(result['selected_test_ids']) + ' covering test ids'} |",
        f"| Estimated share of recorded runtime | {'n/a' if share is None else f'{share:.1%}'} |",
        f"| Real run | scope `{result['actual'].get('scope', '?')}`, {len(result['failed'])} failing tests in {result['junit_reports']} reports |",
        f"| Failing tests the shadow selection includes | {verdict} |",
    ]
    if result["missed"]:
        lines += ["", "Missed:", *(f"- `{t}`" for t in result["missed"][:30])]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--map", type=Path, required=True, help="Gzipped JSON map from coverage_map.py.")
    parser.add_argument("--base", required=True, help="Base revision; the merge base with --head is diffed.")
    parser.add_argument("--head", required=True, help="Head revision.")
    parser.add_argument("--repo", type=Path, default=Path(), help="Repository root (default: the current directory).")
    parser.add_argument("--junit-dir", type=Path, help="JUnit reports of the real run, searched recursively.")
    parser.add_argument("--actual-scope", default="", help="The scope the real run used.")
    parser.add_argument("--out", type=Path, help="Write the full result as JSON here.")
    parser.add_argument("--summary", type=Path, help="Append a Markdown summary here.")
    parser.add_argument("--print-files", action="store_true", help="Print the selected test files, one per line.")
    parser.add_argument(
        "--print-pytest-args",
        action="store_true",
        help="Print what to hand pytest, one per line: whole files where a rule selects the file, test ids otherwise.",
    )
    args = parser.parse_args(argv)

    root = args.repo.resolve()
    try:
        coverage_map = load_map(args.map)
        repo = Repo(root, args.base, args.head)
        selection = Selector(repo, coverage_map).run()
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"coverage_select: {exc}", file=sys.stderr)
        return 2
    result = report(
        selection, coverage_map, read_durations(root), recall(selection, args.junit_dir), {"scope": args.actual_scope}
    )
    if args.out:
        args.out.write_text(json.dumps(result, indent=1))
    if args.summary:
        with args.summary.open("a") as handle:
            handle.write(summary_markdown(result))
    if args.print_files:
        print("\n".join(result["files"]))
    if args.print_pytest_args:
        print("\n".join(selection.pytest_args()))
    print(
        f"coverage_select: {'FULL' if result['full'] else str(result['selected_files']) + ' files'}, "
        f"{result['selected_test_ids']} test ids, ~{result['estimated_seconds'] / 60:.0f} min summed, "
        f"{len(result['failed'])} failed / {len(result['missed'])} missed",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
