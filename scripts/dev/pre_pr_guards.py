#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

SKIP_VARIABLE = "AGNES_SKIP_PRE_PR_GUARDS"
WORKERS = "4"
BASE_REF = "origin/main"
SEPARATORS = frozenset({";", "&&", "||", "|", "&", "\n", "(", ")"})
PR_SUBCOMMANDS = frozenset({"create", "ready"})
GH_VALUE_FLAGS = frozenset({"-R", "--repo"})
GIT_VALUE_FLAGS = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"})
PUSH_DRY_RUN_FLAGS = frozenset({"--dry-run"})
PUSH_DELETE_FLAGS = frozenset({"--delete"})
PUSH_SHORT_SKIP_LETTERS = frozenset({"n", "d"})
PUSH_VALUE_FLAGS = frozenset({"-o", "--push-option", "--repo", "--receive-pack", "--exec"})
WRAPPERS = frozenset({"env", "command", "exec", "time", "nohup"})
CACHE_NAME = "agnes-pre-pr-guards-passed"
LOG_NAME = "agnes-pre-push-gate.jsonl"
TAIL_LINES = 60
REASON_CHARS = 400
SHELLS = frozenset({"bash", "sh", "zsh", "dash", "ksh"})
MAX_SHELL_DEPTH = 4
MAX_BASE_RECHECK = 20
VERDICT_FAILED = 1
CI_ERROR_PREFIX = "::error"
PYPROJECT = "pyproject.toml"
CONFIG_PATH = ("tool", "agnes", "pre_push_gate")
TIMEOUT_KEY = "check_timeout_seconds"
WEB_TOOLS = ("oxfmt", "oxlint")
WEB_LOCK = Path("web") / "pnpm-lock.yaml"
WEB_PACKAGE = Path("web") / "package.json"
WEB_MODULES = Path("web") / "node_modules"
RUFF_INPUTS = frozenset({PYPROJECT})
SUITE_INPUTS = frozenset({".test_durations", "tests/suite_cpu_exceptions.json"})
SUITE_EXCEPTIONS_PREFIX = "tests/suite_cpu_exceptions/"

PASSED = "passed"
FAILED = "failed"
NOT_RUN = "NOT RUN"


@dataclass
class Result:
    name: str
    status: str
    seconds: float = 0.0
    reason: str = ""
    detail: str = ""
    rerun: str = ""


@dataclass
class Check:
    name: str
    command: list[str]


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


def _git_subcommand(rest: list[str]) -> tuple[str | None, list[str]]:
    index = 1
    while index < len(rest):
        token = rest[index]
        if token in GIT_VALUE_FLAGS:
            index += 2
            continue
        if token.startswith("-"):
            index += 1
            continue
        return token, rest[index + 1 :]
    return None, []


def _is_gated_push(args: list[str]) -> bool:
    positional: list[str] = []
    index = 0
    while index < len(args):
        token = args[index]
        if token == "--":
            positional.extend(args[index + 1 :])
            break
        if token in PUSH_DRY_RUN_FLAGS or token in PUSH_DELETE_FLAGS:
            return False
        if token in PUSH_VALUE_FLAGS:
            index += 2
            continue
        if token.startswith("--"):
            index += 1
            continue
        if token.startswith("-") and len(token) > 1:
            if PUSH_SHORT_SKIP_LETTERS & set(token[1:]):
                return False
            index += 1
            continue
        positional.append(token)
        index += 1
    refspecs = positional[1:]
    return not (refspecs and all(spec.startswith(":") for spec in refspecs))


def match(command: str, depth: int = 0) -> tuple[str | None, bool]:
    if depth > MAX_SHELL_DEPTH:
        return "shell", False
    for segment in _segments(command):
        rest, skip = _strip_prefix(segment)
        if not rest:
            continue
        program = os.path.basename(rest[0])
        if program in SHELLS:
            script = _shell_script(rest)
            if script is None:
                if any(token.startswith("-") and "c" in token[1:] for token in rest[1:] if not token.startswith("--")):
                    return "shell", skip
                continue
            nested, nested_skip = match(script, depth + 1)
            if nested:
                return nested, skip or nested_skip
        elif program == "eval":
            nested, nested_skip = match(" ".join(rest[1:]), depth + 1)
            if nested:
                return nested, skip or nested_skip
        elif program == "gh":
            subcommand = _gh_pr_subcommand(rest)
            if subcommand:
                return f"gh pr {subcommand}", skip
        elif program == "git":
            subcommand, args = _git_subcommand(rest)
            if subcommand == "push" and _is_gated_push(args):
                return "git push", skip
    return None, False


def _git(root: Path, *args: str) -> str | None:
    try:
        result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=False)
    except OSError:
        return None
    return result.stdout if result.returncode == 0 else None


def changed(root: Path) -> list[str] | None:
    from scripts.dev.impacted_tests import changed_paths

    try:
        return changed_paths(root, BASE_REF)
    except Exception:  # noqa: BLE001
        return None


def docs_only(root: Path) -> bool:
    from scripts.ci.ci_scope import is_markdown_only_path, runtime_consumer

    paths = changed(root)
    if not paths:
        return False
    try:
        return all(is_markdown_only_path(path) for path in paths) and runtime_consumer(root, paths) is None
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


def _git_file(root: Path, *args: str) -> Path | None:
    path = _git(root, "rev-parse", *args)
    if not path:
        return None
    resolved = Path(path.strip())
    return resolved if resolved.is_absolute() else root / resolved


def cache_path(root: Path) -> Path | None:
    return _git_file(root, "--git-path", CACHE_NAME)


def log_path(root: Path) -> Path | None:
    common = _git_file(root, "--git-common-dir")
    return common / LOG_NAME if common else None


def write_log(root: Path, trigger: str, outcome: str, results: list[Result] | None = None, **extra: str) -> None:
    path = log_path(root)
    if path is None:
        return
    head = _git(root, "rev-parse", "HEAD")
    branch = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
    record = {
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
        "trigger": trigger,
        "outcome": outcome,
        "branch": branch.strip() if branch else None,
        "head": head.strip() if head else None,
        "worktree": str(root),
        **extra,
        "checks": [
            {"name": r.name, "status": r.status, "seconds": round(r.seconds, 1), "reason": r.reason}
            for r in results or []
        ],
    }
    try:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
    except OSError:
        pass


def check_timeout(root: Path) -> tuple[int | None, str | None]:
    try:
        import tomllib
    except ModuleNotFoundError:
        return None, f"Python {sys.version_info.major}.{sys.version_info.minor} has no tomllib; create the .venv"
    try:
        data = tomllib.loads((root / PYPROJECT).read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as error:
        return None, f"cannot read {PYPROJECT}: {error}"
    table: object = data
    for key in CONFIG_PATH:
        table = table.get(key) if isinstance(table, dict) else None
    value = table.get(TIMEOUT_KEY) if isinstance(table, dict) else None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None, f"{PYPROJECT} has no positive integer [{'.'.join(CONFIG_PATH)}] {TIMEOUT_KEY}"
    return value, None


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


def run_bounded(command: list[str], cwd: Path, limit: float) -> tuple[int | None, str]:
    try:
        process = subprocess.Popen(
            command,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )
    except OSError as error:
        return None, f"could not start: {error}"
    try:
        output, _ = process.communicate(timeout=limit)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except OSError:
            process.kill()
        process.communicate()
        return None, f"exceeded the {limit:g}s limit and was stopped"
    return process.returncode, output


def _tail(output: str) -> str:
    return "\n".join(output.strip().splitlines()[-TAIL_LINES:])


def _reason(text: str) -> str:
    return " ".join(text.split())[:REASON_CHARS]


def _first_error(output: str) -> str:
    lines = [line for line in output.splitlines() if line.strip()]
    marked = [line for line in lines if line.startswith(CI_ERROR_PREFIX)]
    return _reason((marked or lines or [""])[0])


def run_check(check: Check, root: Path, limit: float) -> Result:
    started = time.monotonic()
    code, output = run_bounded(check.command, root, limit)
    seconds = time.monotonic() - started
    if code is None:
        return Result(check.name, NOT_RUN, seconds, output)
    if code == 0:
        return Result(check.name, PASSED, seconds)
    tail = _tail(output)
    if code != VERDICT_FAILED:
        return Result(check.name, NOT_RUN, seconds, f"exited {code} without a verdict", tail)
    return Result(check.name, FAILED, seconds, _first_error(tail), tail, shlex.join(check.command))


def failures_on_base(root: Path, failed: list[str], limit: float) -> list[str] | None:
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
        code, output = run_bounded(command, tree, limit)
        return None if code is None else failed_ids(output)
    finally:
        _git(root, "worktree", "remove", "--force", str(tree))
        shutil.rmtree(scratch, ignore_errors=True)


def run_guards(root: Path, python: str, limit: float) -> Result:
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
    started = time.monotonic()
    code, output = run_bounded(command, root, limit)
    seconds = time.monotonic() - started
    name = "guards lane"
    if code is None:
        return Result(name, NOT_RUN, seconds, output)
    if code == 0:
        return Result(name, PASSED, seconds)
    tail = _tail(output)
    if code != VERDICT_FAILED:
        return Result(name, NOT_RUN, seconds, f"pytest exited {code} without a verdict", tail)
    failed = failed_ids(output)
    if failed and len(failed) <= MAX_BASE_RECHECK:
        base_failed = failures_on_base(root, failed, limit)
        if base_failed is not None:
            failed_new, failed_old = new_failures(failed, base_failed)
            if not failed_new:
                return Result(
                    name,
                    PASSED,
                    time.monotonic() - started,
                    f"{len(failed_old)} failing guards already fail on the merge base",
                    "Already failing on the merge base (not yours):\n" + "\n".join(failed_old),
                )
            if failed_old:
                tail = "Already failing on the merge base (not yours):\n" + "\n".join(failed_old) + "\n" + tail
            failed = failed_new
    return Result(
        name, FAILED, time.monotonic() - started, _reason(" ".join(failed) or tail), tail, shlex.join(command)
    )


def _touches(paths: list[str] | None, predicate) -> bool:
    return paths is None or any(predicate(path) for path in paths)


def web_tool_mismatch(root: Path) -> str | None:
    try:
        lock = (root / WEB_LOCK).read_text(encoding="utf-8")
    except OSError as error:
        return f"cannot read {WEB_LOCK}: {error}"
    problems = []
    for tool in WEB_TOOLS:
        pinned = re.search(
            rf"^      {re.escape(tool)}:\n        specifier: .*\n        version: ([^\s(]+)", lock, re.MULTILINE
        )
        try:
            installed = json.loads((root / WEB_MODULES / tool / "package.json").read_text(encoding="utf-8"))["version"]
        except (OSError, ValueError, KeyError, TypeError):
            installed = None
        if pinned is None or installed != pinned.group(1):
            problems.append(f"{tool} {installed or 'missing'}, the branch pins {pinned.group(1) if pinned else '?'}")
    if problems:
        return (
            "installed web tools differ from the branch's pins ("
            + "; ".join(problems)
            + "); run pnpm --dir web install"
        )
    return None


def pnpm_mismatch(root: Path, pnpm: str, limit: float) -> str | None:
    try:
        manager = json.loads((root / WEB_PACKAGE).read_text(encoding="utf-8"))["packageManager"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        return f"cannot read packageManager from {WEB_PACKAGE}: {error!r}"
    pinned = str(manager).split("@", 1)[-1].split("+", 1)[0]
    code, output = run_bounded([pnpm, "--version"], root / "web", limit)
    lines = output.strip().splitlines()
    installed = lines[-1].strip() if code == 0 and lines else None
    if installed != pinned:
        return f"pnpm {installed or 'unavailable'}, the branch pins {pinned}"
    return None


def plan(
    root: Path, paths: list[str] | None, python: str, note: str | None, limit: float
) -> tuple[list[Check], list[Result]]:
    from scripts.ci.suite_cpu_ratchet import TEST_FILE

    checks: list[Check] = []
    skipped: list[Result] = []
    if note and not has_test_dependencies(python):
        skipped.append(
            Result("guards lane", NOT_RUN, reason=f"{note} and it has no pytest and xdist; create the .venv")
        )
    else:
        checks.append(Check("guards lane", []))
    if _touches(paths, lambda path: path.startswith("web/src/")):
        checks.append(Check("inline styles", [python, "scripts/inline_style_ratchet.py"]))
    if _touches(
        paths,
        lambda path: bool(TEST_FILE.match(path)) or path in SUITE_INPUTS or path.startswith(SUITE_EXCEPTIONS_PREFIX),
    ):
        base = _git(root, "rev-parse", BASE_REF)
        head = _git(root, "rev-parse", "HEAD")
        if base and head:
            checks.append(
                Check("suite CPU budget", [python, "scripts/ci/suite_cpu_ratchet.py", base.strip(), head.strip()])
            )
        else:
            skipped.append(Result("suite CPU budget", NOT_RUN, reason=f"cannot resolve {BASE_REF} or HEAD"))
    if _touches(paths, lambda path: path.endswith(".py") or path in RUFF_INPUTS):
        ruff = root / ".venv" / "bin" / "ruff"
        if ruff.is_file():
            checks.append(Check("ruff", [str(ruff), "check", ".", "--output-format=concise"]))
        else:
            skipped.append(Result("ruff", NOT_RUN, reason=f"no {ruff}; create the .venv"))
    if _touches(paths, lambda path: path.startswith("web/")):
        pnpm = shutil.which("pnpm")
        if not (root / WEB_MODULES).is_dir():
            skipped.append(Result("web precheck", NOT_RUN, reason=f"no {WEB_MODULES}; run pnpm --dir web install"))
        elif pnpm is None or shutil.which("node") is None:
            skipped.append(Result("web precheck", NOT_RUN, reason="pnpm or node is not on PATH"))
        else:
            mismatch = pnpm_mismatch(root, pnpm, limit) or web_tool_mismatch(root)
            if mismatch:
                skipped.append(Result("web precheck", NOT_RUN, reason=mismatch))
            else:
                checks.append(Check("web precheck", [pnpm, "--dir", "web", "precheck:check"]))
    return checks, skipped


def run_all(root: Path, checks: list[Check], python: str, limit: float) -> list[Result]:
    def one(check: Check) -> Result:
        if check.name == "guards lane":
            return run_guards(root, python, limit)
        return run_check(check, root, limit)

    if not checks:
        return []
    with ThreadPoolExecutor(max_workers=len(checks)) as pool:
        return list(pool.map(one, checks))


def _summary(results: list[Result]) -> str:
    parts = []
    for result in results:
        text = f"{result.name} {result.status} ({result.seconds:.0f}s)"
        parts.append(f"{text}: {result.reason}" if result.reason else text)
    return "\n".join(f"  {part}" for part in parts)


def decide(payload: dict, root: Path, environ: Mapping[str, str] | None = None) -> tuple[int, str]:
    environ = os.environ if environ is None else environ
    tool_input = payload.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str):
        return 0, ""
    trigger, skip_in_command = match(command)
    if not trigger:
        return 0, ""
    if skip_in_command or environ.get(SKIP_VARIABLE) == "1":
        write_log(root, trigger, "bypass", via="command" if skip_in_command else "environment")
        return 0, f"WARNING: {SKIP_VARIABLE}=1 — the pre-push gate was skipped before `{trigger}`."
    if docs_only(root):
        return 0, "pre-push gate: documentation-only diff, checks skipped."
    key = cache_key(root)
    cache = cache_path(root)
    if key and cache and cache.is_file() and cache.read_text(encoding="utf-8").strip() == key:
        return 0, "pre-push gate: this exact tree already passed."
    limit, problem = check_timeout(root)
    if limit is None:
        write_log(root, trigger, "not run", reason=problem or "")
        return 0, f"WARNING: pre-push gate NOT RUN, {problem}."
    python, note = interpreter(root)
    checks, skipped = plan(root, changed(root), python, note, limit)
    results = run_all(root, checks, python, limit) + skipped
    prefix = f"pre-push gate: {note}\n" if note else ""
    failed = [result for result in results if result.status == FAILED]
    not_run = [result for result in results if result.status == NOT_RUN]
    if failed:
        write_log(root, trigger, "stopped", results)
        details = "\n\n".join(
            f"--- {result.name}, rerun with `{result.rerun}` ---\n{result.detail}" for result in failed
        )
        return 2, (
            f"{prefix}pre-push gate: `{trigger}` was not run because a check failed. Fix the failures below, "
            f"then run the command again.\n{_summary(results)}\n\n{details}\n\n"
            f"Emergency only: {SKIP_VARIABLE}=1 before the command skips this gate."
        )
    if not not_run and key and cache:
        try:
            cache.write_text(key + "\n", encoding="utf-8")
        except OSError:
            pass
    write_log(root, trigger, "incomplete" if not_run else "passed", results)
    headline = "WARNING: pre-push gate passed with checks NOT RUN" if not_run else "pre-push gate: passed"
    return 0, f"{prefix}{headline}\n{_summary(results)}"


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
        print(f"WARNING: pre-push gate NOT RUN, internal error: {error!r}", file=sys.stderr)
        return 0
    if message:
        print(message, file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
