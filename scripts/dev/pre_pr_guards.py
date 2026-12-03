#!/usr/bin/env python3
from __future__ import annotations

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
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

SKIP_VARIABLE = "AGNES_SKIP_PRE_PR_GUARDS"
WORKERS = "4"
BASE_REF = "origin/main"
PUNCTUATION = ";&|()\n"
PR_SUBCOMMANDS = frozenset({"create", "ready"})
GH_VALUE_FLAGS = frozenset({"-R", "--repo"})
GIT_VALUE_FLAGS = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"})
PUSH_DRY_RUN_FLAGS = frozenset({"--dry-run"})
PUSH_DELETE_FLAGS = frozenset({"--delete"})
PUSH_SHORT_SKIP_LETTERS = frozenset({"n", "d"})
PUSH_VALUE_FLAGS = frozenset({"-o", "--push-option", "--repo", "--receive-pack", "--exec"})
WRAPPERS = frozenset({"env", "command", "exec", "time", "nohup"})
CACHE_NAME = "agnes-pre-push-gate-passed"
LOG_NAME = "agnes-pre-push-gate.jsonl"
TAIL_LINES = 60
REASON_CHARS = 400
SHELLS = frozenset({"bash", "sh", "zsh", "dash", "ksh"})
DIRECTORY_COMMANDS = frozenset({"cd", "pushd"})
SUBSHELL_OPEN = "("
SUBSHELL_CLOSE = ")"
HEAD_MOVING_SUBCOMMANDS = frozenset(
    {"commit", "merge", "rebase", "cherry-pick", "reset", "am", "pull", "checkout", "switch", "revert", "update-ref"}
)
LOCAL_BRANCH_PREFIX = "refs/heads/"
UNRESOLVABLE_PATH_CHARS = "$`*?"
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
PNPM_NO_DEPS_CHECK = "--config.verify-deps-before-run=false"
RUFF_INPUTS = frozenset({PYPROJECT})
SUITE_INPUTS = frozenset({".test_durations", "tests/suite_cpu_exceptions.json"})
SUITE_EXCEPTIONS_PREFIX = "tests/suite_cpu_exceptions/"
BODY_FLAGS = frozenset({"--body", "-b"})
BODY_FILE_FLAGS = frozenset({"--body-file", "-F"})
FILL_FLAGS = frozenset({"--fill", "--fill-first", "--fill-verbose", "-f"})
HEAD_FLAGS = frozenset({"--head", "-H"})
CURRENT_BRANCH_HEAD = re.compile(
    r"""(?:--head|-H)[=\s]+["']?\$\((?:git branch --show-current|git rev-parse --abbrev-ref HEAD)\)["']?"""
)
SINGLE_QUOTE = "'"
HEREDOC = re.compile(r"^\$\(cat <<-?\s*['\"]?(\w+)['\"]?\n(.*?)\n\s*\1\s*\)$", re.DOTALL)
OPEN_STATE = "OPEN"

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


class Match(NamedTuple):
    trigger: str | None
    skip: bool = False
    directory: str = ""
    source: str = ""
    unresolved: str = ""
    moves_head: str = ""
    args: tuple[str, ...] = ()
    command: str = ""


def _segments(command: str) -> list[list[str]]:
    lexer = shlex.shlex(command, posix=True, punctuation_chars=PUNCTUATION)
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:
        tokens = command.split()
    segments: list[list[str]] = [[]]
    for token in tokens:
        if token and set(token) <= set(PUNCTUATION):
            segments.append([])
            for char in token:
                if char in (SUBSHELL_OPEN, SUBSHELL_CLOSE):
                    segments.extend([[char], []])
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


def _git_subcommand(rest: list[str]) -> tuple[str | None, list[str], list[str]]:
    directories: list[str] = []
    index = 1
    while index < len(rest):
        token = rest[index]
        if token in GIT_VALUE_FLAGS:
            if token == "-C" and index + 1 < len(rest):
                directories.append(rest[index + 1])
            index += 2
            continue
        if token.startswith("-"):
            index += 1
            continue
        return token, rest[index + 1 :], directories
    return None, [], directories


def _push_refspecs(args: list[str]) -> list[str] | None:
    positional: list[str] = []
    index = 0
    while index < len(args):
        token = args[index]
        if token == "--":
            positional.extend(args[index + 1 :])
            break
        if token in PUSH_DRY_RUN_FLAGS or token in PUSH_DELETE_FLAGS:
            return None
        if token in PUSH_VALUE_FLAGS:
            index += 2
            continue
        if token.startswith("--"):
            index += 1
            continue
        if token.startswith("-") and len(token) > 1:
            if PUSH_SHORT_SKIP_LETTERS & set(token[1:]):
                return None
            index += 1
            continue
        positional.append(token)
        index += 1
    refspecs = [spec.lstrip("+") for spec in positional[1:]]
    if refspecs and all(spec.startswith(":") for spec in refspecs):
        return None
    return refspecs


def _push_source(refspecs: list[str]) -> tuple[str, str]:
    sources = {spec.split(":", 1)[0] for spec in refspecs if not spec.startswith(":")}
    if len(sources) > 1:
        return "", f"the push names several sources ({', '.join(sorted(sources))})"
    source = sources.pop() if sources else ""
    return ("" if source == "HEAD" else source), ""


def _change_directory(directory: str, target: str) -> tuple[str, str]:
    if target == "-" or any(char in target for char in UNRESOLVABLE_PATH_CHARS):
        return directory, f"cannot resolve the directory `{target}`"
    return os.path.join(directory, os.path.expanduser(target)), ""


def match(command: str, depth: int = 0, directory: str = "") -> Match:
    if depth > MAX_SHELL_DEPTH:
        return Match("shell")
    problem = ""
    moving = ""
    scopes: list[tuple[str, str]] = []
    for segment in _segments(command):
        if segment == [SUBSHELL_OPEN]:
            scopes.append((directory, problem))
            continue
        if segment == [SUBSHELL_CLOSE]:
            if scopes:
                directory, problem = scopes.pop()
            continue
        rest, skip = _strip_prefix(segment)
        if not rest:
            continue
        program = os.path.basename(rest[0])
        nested: Match | None = None
        if program in SHELLS:
            script = _shell_script(rest)
            if script is None:
                if any(token.startswith("-") and "c" in token[1:] for token in rest[1:] if not token.startswith("--")):
                    return Match("shell", skip, moves_head=moving)
                continue
            nested = match(script, depth + 1, directory)
        elif program == "eval":
            nested = match(" ".join(rest[1:]), depth + 1, directory)
        elif program in DIRECTORY_COMMANDS:
            targets = [token for token in rest[1:] if token == "-" or not token.startswith("-")]
            directory, moved = _change_directory(directory, targets[0] if targets else "~")
            problem = problem or moved
        elif program == "gh":
            subcommand = _gh_pr_subcommand(rest)
            if subcommand:
                return Match(f"gh pr {subcommand}", skip, directory, "", problem, moving, tuple(rest), command)
        elif program == "git":
            subcommand, args, directories = _git_subcommand(rest)
            refspecs = _push_refspecs(args) if subcommand == "push" else None
            if refspecs is not None:
                target, moved = directory, ""
                for entry in directories:
                    target, step = _change_directory(target, entry)
                    moved = moved or step
                source, several = _push_source(refspecs)
                return Match("git push", skip, target, source, problem or moved or several, moving)
            if subcommand in HEAD_MOVING_SUBCOMMANDS:
                moving = moving or f"git {subcommand}"
        if nested is not None:
            if nested.trigger:
                return nested._replace(
                    skip=skip or nested.skip,
                    unresolved=problem or nested.unresolved,
                    moves_head=moving or nested.moves_head,
                )
            moving = moving or nested.moves_head
    return Match(None, moves_head=moving)


def _git(root: Path, *args: str) -> str | None:
    try:
        result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=False)
    except OSError:
        return None
    return result.stdout if result.returncode == 0 else None


def changed(root: Path, rev: str) -> list[str] | None:
    base = _git(root, "merge-base", rev, BASE_REF)
    if not base:
        return None
    output = _git(root, "diff", "--no-renames", "--name-only", base.strip(), rev)
    return None if output is None else [line for line in output.splitlines() if line.strip()]


def docs_only(root: Path, paths: list[str] | None) -> bool:
    from scripts.ci.ci_scope import is_markdown_only_path, runtime_consumer

    if not paths:
        return False
    try:
        return all(is_markdown_only_path(path) for path in paths) and runtime_consumer(root, paths) is None
    except Exception:  # noqa: BLE001
        return False


def _all_markdown(paths: list[str] | None) -> bool:
    from scripts.ci.ci_scope import is_markdown_only_path

    return bool(paths) and all(is_markdown_only_path(path) for path in paths or [])


def cache_key(root: Path, rev: str) -> str | None:
    base = _git(root, "rev-parse", BASE_REF)
    return f"{rev}:{base.strip()}" if base else None


@contextmanager
def checkout(root: Path, rev: str) -> Iterator[Path | None]:
    head = _git(root, "rev-parse", "HEAD")
    if head and head.strip() == rev and _git(root, "status", "--porcelain") == "":
        yield root
        return
    scratch = Path(tempfile.mkdtemp(prefix="agnes-pre-push-"))
    tree = scratch / "tree"
    try:
        if _git(root, "worktree", "add", "--detach", str(tree), rev) is None:
            yield None
            return
        modules = root / WEB_MODULES
        if modules.is_dir() and (tree / "web").is_dir():
            (tree / WEB_MODULES).symlink_to(modules)
        yield tree
    finally:
        _git(root, "worktree", "remove", "--force", str(tree))
        shutil.rmtree(scratch, ignore_errors=True)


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


def write_log(
    root: Path, trigger: str, outcome: str, results: list[Result] | None = None, rev: str | None = None, **extra: str
) -> None:
    path = log_path(root)
    if path is None:
        return
    head = rev or _git(root, "rev-parse", "HEAD")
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


def failures_on_base(root: Path, rev: str, failed: list[str], limit: float) -> list[str] | None:
    base = _git(root, "merge-base", rev, BASE_REF)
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


def run_guards(root: Path, tree: Path, rev: str, python: str, limit: float) -> Result:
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
    code, output = run_bounded(command, tree, limit)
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
        base_failed = failures_on_base(root, rev, failed, limit)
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
    root: Path, tree: Path, rev: str, paths: list[str] | None, python: str, note: str | None, limit: float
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
        if base:
            checks.append(Check("suite CPU budget", [python, "scripts/ci/suite_cpu_ratchet.py", base.strip(), rev]))
        else:
            skipped.append(Result("suite CPU budget", NOT_RUN, reason=f"cannot resolve {BASE_REF}"))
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
            mismatch = pnpm_mismatch(tree, pnpm, limit) or web_tool_mismatch(tree)
            if mismatch:
                skipped.append(Result("web precheck", NOT_RUN, reason=mismatch))
            else:
                checks.append(Check("web precheck", [pnpm, "--dir", "web", PNPM_NO_DEPS_CHECK, "precheck:check"]))
    return checks, skipped


def run_all(root: Path, tree: Path, rev: str, checks: list[Check], python: str, limit: float) -> list[Result]:
    def one(check: Check) -> Result:
        if check.name == "guards lane":
            return run_guards(root, tree, rev, python, limit)
        return run_check(check, tree, limit)

    if not checks:
        return []
    with ThreadPoolExecutor(max_workers=len(checks)) as pool:
        return list(pool.map(one, checks))


def _single_quoted(command: str, flag: str) -> bool:
    lexer = shlex.shlex(command, posix=False, punctuation_chars=PUNCTUATION)
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:
        return False
    for index, token in enumerate(tokens):
        if token.startswith(f"{flag}="):
            return token[len(flag) + 1 :].startswith(SINGLE_QUOTE)
        if token == flag and index + 1 < len(tokens):
            return tokens[index + 1].startswith(SINGLE_QUOTE)
    return False


def _literal(value: str, quoted: bool = False) -> str | None:
    if quoted:
        return value
    heredoc = HEREDOC.match(value)
    if heredoc:
        return heredoc.group(2)
    return None if "$" in value or "`" in value else value


def _create_tokens(args: tuple[str, ...], command: str) -> tuple[str, ...]:
    lexer = shlex.shlex(command, posix=True, punctuation_chars=PUNCTUATION)
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:
        return args
    for index in range(len(tokens) - 2):
        if tokens[index : index + 2] == ["pr", "create"]:
            out = []
            for token in tokens[index + 2 :]:
                if token and set(token) <= set(PUNCTUATION) and not set(token) <= {SUBSHELL_OPEN, SUBSHELL_CLOSE}:
                    break
                out.append(token)
            return tuple(out)
    return args


def create_body(args: tuple[str, ...], directory: Path, command: str = "") -> tuple[str | None, str]:
    args = _create_tokens(args, command) if command else args
    index = 0
    while index < len(args):
        token = args[index]
        flag, _, inline = token.partition("=")
        value = inline if inline else (args[index + 1] if index + 1 < len(args) else "")
        if flag in BODY_FLAGS:
            body = _literal(value, _single_quoted(command, flag))
            return body, "" if body is not None else "the description is built by the shell"
        if flag in BODY_FILE_FLAGS:
            if value == "-" or not value or _literal(value, _single_quoted(command, flag)) is None:
                return None, "the description comes from standard input or a shell expression"
            try:
                return (directory / os.path.expanduser(value)).read_text(encoding="utf-8"), ""
            except OSError as error:
                return None, f"cannot read the description file: {error}"
        if token in FILL_FLAGS:
            return None, "the description is filled from commit messages"
        index += 1
    return None, "the command gives no description"


def create_head(args: tuple[str, ...]) -> str | None:
    for index, token in enumerate(args):
        flag, _, inline = token.partition("=")
        if flag in HEAD_FLAGS:
            value = inline or (args[index + 1] if index + 1 < len(args) else "")
            return value.rsplit(":", 1)[-1] or None
    return None


def _gh_target(args: tuple[str, ...], subcommand: str) -> list[str]:
    flags: list[str] = []
    positional: list[str] = []
    index = 1
    while index < len(args):
        token = args[index]
        if token in GH_VALUE_FLAGS and index + 1 < len(args):
            flags += [token, args[index + 1]]
            index += 2
            continue
        if not token.startswith("-"):
            positional.append(token)
        index += 1
    after = positional[positional.index(subcommand) + 1 :] if subcommand in positional else []
    return after[:1] + flags


def open_pr(root: Path, target: list[str], limit: float) -> tuple[str | None, str | None]:
    gh = shutil.which("gh")
    if gh is None:
        return None, None
    code, output = run_bounded([gh, "pr", "view", *target, "--json", "body,state,headRefOid"], root, limit)
    if code != 0:
        return None, None
    try:
        data = json.loads(output)
    except ValueError:
        return None, None
    if not isinstance(data, dict) or data.get("state") != OPEN_STATE:
        return None, None
    return str(data.get("body") or ""), str(data.get("headRefOid") or "") or None


def _local_commit(root: Path, ref: str) -> str | None:
    resolved = _git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    return resolved.strip() if resolved else None


def evidence_report(root: Path, rev: str, found: Match, cwd: Path) -> str:
    from scripts.ci.pr_evidence import NOT_NEEDED, assess, load_rules

    limit = float(load_rules()["lookup_timeout_seconds"])
    note = ""
    if found.trigger == "gh pr create":
        body, note = create_body(found.args, cwd / found.directory, found.command)
        head = (
            None
            if CURRENT_BRANCH_HEAD.search(found.command)
            else create_head(_create_tokens(found.args, found.command))
        )
        if head and _literal(head) is None:
            return (
                "\n\npre-push gate: `--head` is a shell expression the gate does not evaluate, so the evidence check "
                "did not run; name the branch or use the current one."
            )
        if head:
            selected = _local_commit(root, f"{LOCAL_BRANCH_PREFIX}{head}")
            if selected is None:
                return (
                    f"\n\npre-push gate: `--head {head}` is not a local branch here, so the evidence check did not run."
                )
            rev = selected
    elif found.trigger == "gh pr ready":
        body, head_oid = open_pr(root, _gh_target(found.args, "ready"), limit)
        note = "" if body is not None else "cannot read the pull request's description"
        if head_oid:
            selected = _local_commit(root, head_oid)
            if selected is None:
                return (
                    f"\n\npre-push gate: the pull request's head {head_oid[:10]} is not in this checkout, so the "
                    "evidence check did not run; fetch it to get the report."
                )
            rev = selected
    else:
        branch = found.source or (_git(root, "rev-parse", "--abbrev-ref", "HEAD") or "").strip()
        body = open_pr(root, [branch], limit)[0] if branch and branch != "HEAD" else None
    status, text = assess(root, BASE_REF, rev, body)
    if status == NOT_NEEDED:
        return ""
    if note:
        text = f"pre-push gate: {note}, so the evidence check shows only what will be needed; the PR evidence CI job reports on the description.\n{text}"
    return "\n\n" + text


def _summary(results: list[Result]) -> str:
    parts = []
    for result in results:
        text = f"{result.name} {result.status} ({result.seconds:.0f}s)"
        parts.append(f"{text}: {result.reason}" if result.reason else text)
    return "\n".join(f"  {part}" for part in parts)


def _not_run(root: Path, trigger: str, problem: str, rev: str | None = None) -> tuple[int, str]:
    write_log(root, trigger, "not run", rev=rev, reason=problem)
    return 0, f"WARNING: pre-push gate NOT RUN, {problem}."


def decide(payload: dict, root: Path, environ: Mapping[str, str] | None = None) -> tuple[int, str]:
    environ = os.environ if environ is None else environ
    tool_input = payload.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str):
        return 0, ""
    found = match(command)
    trigger = found.trigger
    if not trigger:
        return 0, ""
    problem = found.unresolved
    if found.directory and not problem:
        cwd = payload.get("cwd")
        start = (Path(cwd) if isinstance(cwd, str) and cwd else root) / found.directory
        top = _git(start, "rev-parse", "--show-toplevel")
        if top:
            root = Path(top.strip())
        else:
            problem = f"`{found.directory}` is not inside a git checkout"
    if found.skip or environ.get(SKIP_VARIABLE) == "1":
        write_log(root, trigger, "bypass", via="command" if found.skip else "environment")
        return 0, f"WARNING: {SKIP_VARIABLE}=1 — the pre-push gate was skipped before `{trigger}`."
    if found.moves_head:
        write_log(root, trigger, "chained", moves=found.moves_head)
        return 2, (
            f"pre-push gate: `{found.moves_head}` runs before `{trigger}` in the same command, so the gate cannot "
            f"check the commit `{trigger}` will send. Run `{found.moves_head}` as its own command, then "
            f"`{trigger}` as a separate one."
        )
    if problem:
        return _not_run(root, trigger, problem)
    source = "HEAD"
    if found.source:
        branch = f"{LOCAL_BRANCH_PREFIX}{found.source}"
        if _git(root, "rev-parse", "--verify", "--quiet", branch):
            source = branch
        else:
            full = _git(root, "rev-parse", "--symbolic-full-name", found.source)
            source = full.strip() if full else ""
        if not source.startswith(LOCAL_BRANCH_PREFIX):
            return _not_run(
                root, trigger, f"`{found.source}` is not HEAD or a local branch, and only those are checked"
            )
    resolved = _git(root, "rev-parse", "--verify", "--quiet", f"{source}^{{commit}}")
    if not resolved:
        return _not_run(root, trigger, f"cannot resolve the pushed revision `{source}`")
    rev = resolved.strip()
    cwd = payload.get("cwd")
    try:
        evidence = evidence_report(root, rev, found, Path(cwd) if isinstance(cwd, str) and cwd else root)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        evidence = f"\npre-push gate: the evidence check could not run: {error!r}"
    paths = changed(root, rev)
    if _all_markdown(paths):
        with checkout(root, rev) as tree:
            if tree is not None and docs_only(tree, paths):
                return 0, "pre-push gate: documentation-only diff, checks skipped." + evidence
    key = cache_key(root, rev)
    cache = cache_path(root)
    if key and cache and cache.is_file() and cache.read_text(encoding="utf-8").strip() == key:
        return 0, f"pre-push gate: {rev[:10]} already passed." + evidence
    limit, config_problem = check_timeout(root)
    if limit is None:
        return _not_run(root, trigger, config_problem or "", rev)
    python, note = interpreter(root)
    with checkout(root, rev) as tree:
        if tree is None:
            return _not_run(root, trigger, f"could not check out {rev[:10]}", rev)
        checks, skipped = plan(root, tree, rev, paths, python, note, limit)
        results = run_all(root, tree, rev, checks, python, limit) + skipped
    prefix = f"pre-push gate: {note}\n" if note else ""
    prefix += f"pre-push gate: checked {rev[:10]}, the commit `{trigger}` sends, not the working tree.\n"
    failed = [result for result in results if result.status == FAILED]
    not_run = [result for result in results if result.status == NOT_RUN]
    if failed:
        write_log(root, trigger, "stopped", results, rev)
        details = "\n\n".join(
            f"--- {result.name}, rerun with `{result.rerun}` ---\n{result.detail}" for result in failed
        )
        return 2, (
            f"{prefix}pre-push gate: `{trigger}` was not run because a check failed. Fix the failures below, "
            f"commit, then run the command again.\n{_summary(results)}\n\n{details}\n\n"
            f"Emergency only: {SKIP_VARIABLE}=1 before the command skips this gate.{evidence}"
        )
    if not not_run and key and cache:
        try:
            cache.write_text(key + "\n", encoding="utf-8")
        except OSError:
            pass
    write_log(root, trigger, "incomplete" if not_run else "passed", results, rev)
    headline = "WARNING: pre-push gate passed with checks NOT RUN" if not_run else "pre-push gate: passed"
    return 0, f"{prefix}{headline}\n{_summary(results)}{evidence}"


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
        if code == 0:
            context = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": message}}
            print(json.dumps(context))
    return code


if __name__ == "__main__":
    sys.exit(main())
