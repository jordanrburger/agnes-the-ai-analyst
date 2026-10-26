#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
import os
import shlex
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

SKIP_VARIABLE = "AGNES_SKIP_PRE_PR_GUARDS"
TIMEOUT_SECONDS = 540
WORKERS = "4"
BASE_REF = "origin/main"
SEPARATORS = frozenset({";", "&&", "||", "|", "&", "\n", "(", ")"})
PR_SUBCOMMANDS = frozenset({"create", "ready"})
GH_VALUE_FLAGS = frozenset({"-R", "--repo"})
WRAPPERS = frozenset({"env", "command", "exec", "time", "nohup"})
CACHE_NAME = "agnes-pre-pr-guards-passed"
TAIL_LINES = 60


def _segments(command: str) -> list[list[str]]:
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|()\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:
        tokens = command.split()
    segments: list[list[str]] = [[]]
    for token in tokens:
        if token in SEPARATORS:
            segments.append([])
        else:
            segments[-1].append(token)
    return [segment for segment in segments if segment]


def _strip_prefix(segment: list[str]) -> tuple[list[str], bool]:
    skip = False
    index = 0
    while index < len(segment):
        token = segment[index]
        if "=" in token and not token.startswith("-") and token.split("=", 1)[0].replace("_", "").isalnum():
            if token == f"{SKIP_VARIABLE}=1":
                skip = True
            index += 1
        elif token in WRAPPERS:
            index += 1
        else:
            break
    return segment[index:], skip


def match(command: str) -> tuple[bool, bool]:
    for segment in _segments(command):
        rest, skip = _strip_prefix(segment)
        if len(rest) < 2 or rest[0] != "gh":
            continue
        args: list[str] = []
        index = 1
        while index < len(rest) and len(args) < 2:
            token = rest[index]
            if token in GH_VALUE_FLAGS:
                index += 2
                continue
            if token.startswith("-"):
                index += 1
                continue
            args.append(token)
            index += 1
        if len(args) == 2 and args[0] == "pr" and args[1] in PR_SUBCOMMANDS:
            return True, skip
    return False, False


def _git(root: Path, *args: str) -> str | None:
    try:
        result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=False)
    except OSError:
        return None
    return result.stdout if result.returncode == 0 else None


def docs_only(root: Path) -> bool:
    from scripts.ci.ci_scope import is_markdown_only_path
    from scripts.dev.impacted_tests import changed_paths

    try:
        paths = changed_paths(root, BASE_REF)
    except Exception:  # noqa: BLE001
        return False
    return bool(paths) and all(is_markdown_only_path(path) for path in paths)


def cache_key(root: Path) -> str | None:
    head = _git(root, "rev-parse", "HEAD")
    diff = _git(root, "diff", "HEAD")
    if head is None or diff is None:
        return None
    return f"{head.strip()}:{hashlib.sha256(diff.encode()).hexdigest()}"


def cache_path(root: Path) -> Path | None:
    path = _git(root, "rev-parse", "--git-path", CACHE_NAME)
    if not path:
        return None
    resolved = Path(path.strip())
    return resolved if resolved.is_absolute() else root / resolved


def interpreter(root: Path) -> tuple[str, str | None]:
    venv = root / ".venv" / "bin" / "python"
    if venv.is_file():
        return str(venv), None
    return "python3", f"no {venv}; fell back to python3 on PATH"


def run_lane(root: Path) -> tuple[int, str, str | None]:
    python, note = interpreter(root)
    command = [python, "-m", "pytest", "tests/", "connectors/", "--lane", "guards", "-n", WORKERS, "-q", "--tb=short"]
    try:
        result = subprocess.run(command, cwd=root, capture_output=True, text=True, check=False, timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        return 1, f"the guards lane did not finish in {TIMEOUT_SECONDS}s", note
    output = (result.stdout + result.stderr).strip().splitlines()
    return result.returncode, "\n".join(output[-TAIL_LINES:]), note


def decide(payload: dict, root: Path, environ: Mapping[str, str] | None = None) -> tuple[int, str]:
    environ = os.environ if environ is None else environ
    tool_input = payload.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str):
        return 0, ""
    is_pr, skip_in_command = match(command)
    if not is_pr:
        return 0, ""
    if skip_in_command or environ.get(SKIP_VARIABLE) == "1":
        return 0, f"WARNING: {SKIP_VARIABLE}=1 — the guards lane was skipped before this PR command."
    if docs_only(root):
        return 0, "pre-PR guards: documentation-only diff, lane skipped."
    key = cache_key(root)
    cache = cache_path(root)
    if key and cache and cache.is_file() and cache.read_text(encoding="utf-8").strip() == key:
        return 0, "pre-PR guards: this exact tree already passed the guards lane."
    code, tail, note = run_lane(root)
    prefix = f"pre-PR guards: {note}\n" if note else ""
    if code == 0:
        if key and cache:
            try:
                cache.write_text(key + "\n", encoding="utf-8")
            except OSError:
                pass
        return 0, f"{prefix}pre-PR guards: the guards lane passed."
    return 2, (
        f"{prefix}pre-PR guards: the guards lane failed, so this PR command was not run. Fix the failures below, "
        "then run the command again (rerun just the lane with "
        "`pytest tests/ connectors/ --lane guards -n 4 -q`).\n"
        f"{tail}\n"
        f"Emergency only: {SKIP_VARIABLE}=1 before the command skips this check."
    )


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        return 0
    if not isinstance(payload, dict):
        return 0
    cwd = payload.get("cwd")
    start = Path(cwd) if isinstance(cwd, str) and cwd else ROOT
    top = _git(start, "rev-parse", "--show-toplevel")
    root = Path(top.strip()) if top else ROOT
    code, message = decide(payload, root)
    if message:
        print(message, file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
