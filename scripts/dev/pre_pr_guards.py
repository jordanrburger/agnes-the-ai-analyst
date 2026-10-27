#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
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
SHELLS = frozenset({"bash", "sh", "zsh", "dash", "ksh"})
MAX_SHELL_DEPTH = 4
MAX_BASE_RECHECK = 20
BASE_TIMEOUT_SECONDS = 300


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


def _shell_script(rest: list[str]) -> str | None:
    for index, token in enumerate(rest[1:], start=1):
        if token.startswith("-") and not token.startswith("--") and "c" in token[1:]:
            return rest[index + 1] if index + 1 < len(rest) else None
    return None


def _gh_pr_subcommand(rest: list[str]) -> str | None:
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
    if len(args) == 2 and args[0] == "pr" and args[1] in PR_SUBCOMMANDS and "--undo" not in rest:
        return args[1]
    return None


def match(command: str, depth: int = 0) -> tuple[bool, bool]:
    if depth > MAX_SHELL_DEPTH:
        return True, False
    for segment in _segments(command):
        rest, skip = _strip_prefix(segment)
        if not rest:
            continue
        program = os.path.basename(rest[0])
        if program in SHELLS:
            script = _shell_script(rest)
            if script is None:
                if any(token.startswith("-") and "c" in token[1:] for token in rest[1:] if not token.startswith("--")):
                    return True, skip
                continue
            nested, nested_skip = match(script, depth + 1)
            if nested:
                return True, skip or nested_skip
        elif program == "eval":
            nested, nested_skip = match(" ".join(rest[1:]), depth + 1)
            if nested:
                return True, skip or nested_skip
        elif program == "gh" and _gh_pr_subcommand(rest):
            return True, skip
    return False, False


def _git(root: Path, *args: str) -> str | None:
    try:
        result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=False)
    except OSError:
        return None
    return result.stdout if result.returncode == 0 else None


def docs_only(root: Path) -> bool:
    from scripts.ci.ci_scope import is_markdown_only_path, runtime_consumer
    from scripts.dev.impacted_tests import changed_paths

    try:
        paths = changed_paths(root, BASE_REF)
        return (
            bool(paths) and all(is_markdown_only_path(path) for path in paths) and runtime_consumer(root, paths) is None
        )
    except Exception:  # noqa: BLE001
        return False


def cache_key(root: Path) -> str | None:
    head = _git(root, "rev-parse", "HEAD")
    diff = _git(root, "diff", "HEAD")
    untracked = _git(root, "ls-files", "--others", "--exclude-standard", "-z")
    if head is None or diff is None or untracked is None:
        return None
    digest = hashlib.sha256(diff.encode())
    for name in sorted(filter(None, untracked.split("\0"))):
        digest.update(name.encode() + b"\0")
        try:
            digest.update((root / name).read_bytes())
        except OSError:
            digest.update(b"unreadable")
    return f"{head.strip()}:{digest.hexdigest()}"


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


def has_test_dependencies(python: str) -> bool:
    try:
        result = subprocess.run([python, "-c", "import pytest, xdist"], capture_output=True, check=False, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def failed_ids(output: str) -> list[str]:
    ids = []
    for line in output.splitlines():
        if line.startswith(("FAILED ", "ERROR ")):
            ids.append(line.split(" ", 1)[1].split(" - ", 1)[0].strip())
    return ids


def new_failures(failed: list[str], base_failed: list[str]) -> tuple[list[str], list[str]]:
    base = set(base_failed)
    return [item for item in failed if item not in base], [item for item in failed if item in base]


def run_lane(root: Path) -> tuple[int, str, list[str]]:
    python, _ = interpreter(root)
    command = [
        python,
        "-m",
        "pytest",
        "tests/",
        "connectors/",
        "--lane",
        "guards",
        "-n",
        WORKERS,
        "-q",
        "--tb=short",
        "-rfE",
    ]
    try:
        result = subprocess.run(command, cwd=root, capture_output=True, text=True, check=False, timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        return 1, f"the guards lane did not finish in {TIMEOUT_SECONDS}s", []
    output = result.stdout + result.stderr
    tail = "\n".join(output.strip().splitlines()[-TAIL_LINES:])
    return result.returncode, tail, failed_ids(output)


def failures_on_base(root: Path, failed: list[str]) -> list[str] | None:
    base = _git(root, "merge-base", "HEAD", BASE_REF)
    if not base:
        return None
    python, _ = interpreter(root)
    files = sorted({item.split("::", 1)[0] for item in failed})
    scratch = Path(tempfile.mkdtemp(prefix="agnes-guards-base-"))
    tree = scratch / "tree"
    try:
        if _git(root, "worktree", "add", "--detach", str(tree), base.strip()) is None:
            return None
        command = [python, "-m", "pytest", *files, "-q", "--tb=no", "-rfE", "-p", "no:cacheprovider"]
        try:
            result = subprocess.run(
                command, cwd=tree, capture_output=True, text=True, check=False, timeout=BASE_TIMEOUT_SECONDS
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        return failed_ids(result.stdout + result.stderr)
    finally:
        _git(root, "worktree", "remove", "--force", str(tree))
        shutil.rmtree(scratch, ignore_errors=True)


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
    python, note = interpreter(root)
    if note and not has_test_dependencies(python):
        return 0, f"WARNING: pre-PR guards NOT RUN, {note} and it has no pytest and xdist. Create the .venv."
    prefix = f"pre-PR guards: {note}\n" if note else ""
    code, tail, failed = run_lane(root)
    if code == 0:
        if key and cache:
            try:
                cache.write_text(key + "\n", encoding="utf-8")
            except OSError:
                pass
        return 0, f"{prefix}pre-PR guards: the guards lane passed."
    if code != 1:
        return 0, f"WARNING: {prefix}pre-PR guards NOT RUN, pytest exited {code} without a verdict.\n{tail}"
    preexisting_note = ""
    if failed and len(failed) <= MAX_BASE_RECHECK:
        base_failed = failures_on_base(root, failed)
        if base_failed is not None:
            failed_new, failed_old = new_failures(failed, base_failed)
            if not failed_new:
                return 0, (
                    f"{prefix}pre-PR guards: every failing guard already fails on the merge base "
                    f"({len(failed_old)}), so this PR is not blocked:\n" + "\n".join(failed_old)
                )
            if failed_old:
                preexisting_note = "Already failing on the merge base (not yours):\n" + "\n".join(failed_old) + "\n"
    return 2, (
        f"{prefix}pre-PR guards: the guards lane failed, so this PR command was not run. Fix the failures below, "
        "then run the command again (rerun just the lane with "
        "`pytest tests/ connectors/ --lane guards -n 4 -q`).\n"
        f"{preexisting_note}{tail}\n"
        f"Emergency only: {SKIP_VARIABLE}=1 before the command skips this check."
    )


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        if not isinstance(payload, dict):
            return 0
        cwd = payload.get("cwd")
        start = Path(cwd) if isinstance(cwd, str) and cwd else ROOT
        top = _git(start, "rev-parse", "--show-toplevel")
        root = Path(top.strip()) if top else ROOT
        code, message = decide(payload, root)
    except Exception as error:  # noqa: BLE001
        print(f"WARNING: pre-PR guards NOT RUN, internal error: {error!r}", file=sys.stderr)
        return 0
    if message:
        print(message, file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
