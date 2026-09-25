#!/usr/bin/env python3
from __future__ import annotations

import ast
import re
import subprocess
import sys
from collections.abc import Callable, Iterable
from pathlib import Path

FULL = "full"
DOCS = "docs"

_SHA_PATTERN = re.compile(r"^[0-9a-f]{7,40}$")
_TEST_FILE = re.compile(r"^(tests|connectors)/(?:[A-Za-z0-9_.-]+/)*test_[A-Za-z0-9_]+\.py$")
_MARKDOWN_TREES = ("docs/", ".claude/", "changelog.d/")
_ROOT_FILES = frozenset({"LICENSE"})
_RUNTIME_ROOTS = ("app", "src", "cli", "services", "connectors", "config", "scripts")
_SELF = "scripts/ci/ci_scope.py"
# Basenames too common to identify a file on their own: runtime code names
# them in unrelated senses (a workspace allowlist holding "README.md"). A
# markdown file inside a tree with one of these names counts as read only when
# one runtime file names its full path, or names both the basename and the
# tree root (a path joined from parts, e.g. ROOT / "docs" / "README.md").
_GENERIC_BASENAMES = frozenset({"README.md", "CLAUDE.md", "AGENTS.md", "SKILL.md", "CHANGELOG.md", "index.md"})

ALWAYS_RUN = (
    "tests/test_changelog_integrity.py",
    "tests/test_document_links.py",
    "tests/test_verify_syncmap.py",
)

Matcher = Callable[[str], bool]


def is_markdown_only_path(path: str) -> bool:
    if path in _ROOT_FILES:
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
    matchers = [(path, _runtime_matcher(path)) for path in changed]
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


def changed_paths(repo_dir: Path, base_sha: str, head_sha: str) -> list[str]:
    merge_base = _run_git(repo_dir, "merge-base", base_sha, head_sha)
    if merge_base.returncode != 0:
        raise RuntimeError(f"git merge-base {base_sha} {head_sha} failed: {merge_base.stderr.strip()}")
    diff = _run_git(repo_dir, "diff", "--no-renames", "--name-only", merge_base.stdout.strip(), head_sha, "--")
    if diff.returncode != 0:
        raise RuntimeError(f"git diff failed: {diff.stderr.strip()}")
    return [line for line in diff.stdout.splitlines() if line.strip()]


def decide(repo_dir: Path, base_sha: str, head_sha: str) -> tuple[str, list[str], str]:
    for sha in (base_sha, head_sha):
        if not _SHA_PATTERN.match(sha):
            return FULL, [], f"{sha!r} does not look like a git SHA"
    try:
        changed = changed_paths(repo_dir, base_sha, head_sha)
    except RuntimeError as error:
        return FULL, [], str(error)
    if not changed:
        return FULL, [], "empty diff"
    code = [path for path in changed if not is_markdown_only_path(path)]
    if code:
        return FULL, [], f"non-markdown path changed: {code[0]}"
    try:
        consumer = runtime_consumer(repo_dir, changed)
        tests = select_tests(repo_dir, changed)
    except (RuntimeError, SyntaxError, UnicodeDecodeError) as error:
        return FULL, [], f"test selection failed: {error}"
    if consumer:
        return FULL, [], f"{consumer[0]} is read at runtime by {consumer[1]}"
    return DOCS, tests, f"markdown-only diff ({len(changed)} files), {len(tests)} test files reference it"


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2:
        print("usage: ci_scope.py <base_sha> <head_sha>", file=sys.stderr)
        return 2
    scope, tests, reason = decide(Path.cwd(), *argv)
    print(f"scope={scope}")
    print(f"tests={' '.join(tests)}")
    print(f"# reason: {reason}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
