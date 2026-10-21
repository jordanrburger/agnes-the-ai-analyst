#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
LOCK_FILE = REPO_ROOT / "uv.lock"
DEFAULT_BASE = "origin/main"
LOCKED_RUFF = re.compile(r'^\[\[package\]\]\nname = "ruff"\nversion = "([^"]+)"', re.MULTILINE)
SYNTAX_ERROR = "invalid-syntax"


class RatchetError(RuntimeError):
    pass


@dataclass(frozen=True)
class Violation:
    code: str
    row: int
    column: int
    message: str


@dataclass(frozen=True)
class ChangedFile:
    path: str
    base_path: str | None


@dataclass(frozen=True)
class Regression:
    path: str
    code: str
    before: int
    after: int
    violations: tuple[Violation, ...]


def git(*args: str, env: dict[str, str] | None = None) -> str:
    result = subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=False, env=env)
    if result.returncode != 0:
        raise RatchetError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def locked_ruff_version(lock_text: str) -> str:
    match = LOCKED_RUFF.search(lock_text)
    if match is None:
        raise RatchetError(f"{LOCK_FILE.name} pins no ruff version")
    return match.group(1)


def ruff_command() -> list[str]:
    beside_python = Path(sys.executable).parent / "ruff"
    if beside_python.is_file():
        return [str(beside_python)]
    found = shutil.which("ruff")
    if found is None:
        raise RatchetError("ruff is not installed")
    return [found]


def installed_ruff_version(command: list[str]) -> str:
    result = subprocess.run([*command, "--version"], capture_output=True, text=True, check=False)
    return result.stdout.strip().removeprefix("ruff ").strip()


def changed_python_files(name_status: str) -> list[ChangedFile]:
    changed: list[ChangedFile] = []
    for line in name_status.splitlines():
        fields = line.split("\t")
        if len(fields) < 2:
            continue
        status = fields[0][:1]
        if status == "D":
            continue
        if status in ("R", "C") and len(fields) == 3:
            path, base_path = fields[2], fields[1] if status == "R" else None
        else:
            path, base_path = fields[1], None if status == "A" else fields[1]
        if path.endswith(".py"):
            changed.append(ChangedFile(path, base_path if base_path and base_path.endswith(".py") else None))
    return changed


def parse_violations(ruff_json: str) -> list[Violation]:
    return [
        Violation(
            code=entry.get("code") or SYNTAX_ERROR,
            row=entry["location"]["row"],
            column=entry["location"]["column"],
            message=entry["message"],
        )
        for entry in json.loads(ruff_json or "[]")
    ]


def lint(command: list[str], path: str, source: str) -> list[Violation]:
    if not source:
        return []
    result = subprocess.run(
        [*command, "check", "--force-exclude", "--output-format=json", "--stdin-filename", path, "-"],
        cwd=REPO_ROOT,
        input=source,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode not in (0, 1):
        raise RatchetError(f"ruff failed on {path}: {result.stderr.strip()}")
    return parse_violations(result.stdout)


def regressions(path: str, before: list[Violation], after: list[Violation]) -> list[Regression]:
    before_counts = Counter(v.code for v in before)
    after_counts = Counter(v.code for v in after)
    return [
        Regression(
            path=path,
            code=code,
            before=before_counts[code],
            after=count,
            violations=tuple(v for v in after if v.code == code),
        )
        for code, count in sorted(after_counts.items())
        if count > before_counts[code]
    ]


def source_at(ref: str | None, path: str) -> str:
    if ref is None:
        candidate = REPO_ROOT / path
        return candidate.read_text(encoding="utf-8", errors="replace") if candidate.is_file() else ""
    if not git("ls-tree", "--name-only", ref, "--", path).strip():
        return ""
    return git("show", f"{ref}:{path}")


def working_tree_name_status(merge_base: str) -> str:
    index = Path(git("rev-parse", "--path-format=absolute", "--git-path", "index").strip())
    with tempfile.TemporaryDirectory() as scratch:
        scratch_index = Path(scratch) / "index"
        if index.is_file():
            shutil.copyfile(index, scratch_index)
        env = {**os.environ, "GIT_INDEX_FILE": str(scratch_index)}
        git("add", "--all", "--intent-to-add", env=env)
        return git("diff", "-M", "--name-status", merge_base, env=env)


def changed_files(merge_base: str, head: str | None) -> list[ChangedFile]:
    if head is None:
        name_status = working_tree_name_status(merge_base)
    else:
        name_status = git("diff", "-M", "--name-status", merge_base, head)
    return changed_python_files(name_status)


def collect(base: str, head: str | None, command: list[str]) -> tuple[str, list[ChangedFile], list[Regression]]:
    merge_base = git("merge-base", base, head or "HEAD").strip()
    files = changed_files(merge_base, head)
    found: list[Regression] = []
    for changed in files:
        before = lint(command, changed.path, source_at(merge_base, changed.base_path)) if changed.base_path else []
        after = lint(command, changed.path, source_at(head, changed.path))
        found += regressions(changed.path, before, after)
    return merge_base, files, found


def render(found: list[Regression], *, annotations: bool) -> list[str]:
    lines: list[str] = []
    for regression in found:
        lines.append(f"{regression.path}: {regression.code} went from {regression.before} to {regression.after}")
        for v in regression.violations:
            if annotations:
                message = " ".join(v.message.split())
                lines.append(
                    f"::error file={regression.path},line={v.row},col={v.column},title=ruff {v.code}::{message}"
                )
            else:
                lines.append(f"  {regression.path}:{v.row}:{v.column} {v.code} {v.message}")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Refuse a change that adds ruff violations to the Python files it touches. "
            "Each changed file is linted before and after the change with the ruff version pinned in uv.lock; "
            "a rule whose count grows in a file fails. Untouched files and existing violations are not judged."
        )
    )
    parser.add_argument("base", nargs="?", default=DEFAULT_BASE, help=f"Base ref (default: {DEFAULT_BASE}).")
    parser.add_argument(
        "head", nargs="?", default=None, help="Head ref (default: the working tree, untracked included)."
    )
    parser.add_argument("--annotations", action="store_true", help="Print findings as GitHub Actions annotations.")
    parser.add_argument("--print-locked-version", action="store_true", help="Print the ruff version uv.lock pins.")
    args = parser.parse_args(argv)

    try:
        locked = locked_ruff_version(LOCK_FILE.read_text(encoding="utf-8"))
        if args.print_locked_version:
            print(locked)
            return 0
        command = ruff_command()
        installed = installed_ruff_version(command)
        if installed != locked:
            raise RatchetError(
                f"ruff {installed} is installed but uv.lock pins {locked}; the rule set differs between versions. "
                f'Install the pinned one: uv pip install "ruff=={locked}"'
            )
        merge_base, files, found = collect(args.base, args.head, command)
    except (RatchetError, OSError) as error:
        message = " ".join(str(error).split())
        print(f"::error title=ruff ratchet::{message}" if args.annotations else f"ruff-ratchet: {message}")
        return 2

    for line in render(found, annotations=args.annotations):
        print(line)
    if found:
        print(
            f"ruff-ratchet: {len(found)} rule(s) gained violations in the changed files against {merge_base[:10]}. "
            "Fix them; `ruff check --fix <file>` handles the fixable ones."
        )
        return 1
    print(f"ruff-ratchet: clean, {len(files)} changed Python file(s) against {merge_base[:10]} (ruff {locked})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
