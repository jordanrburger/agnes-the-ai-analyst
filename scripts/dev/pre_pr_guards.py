#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

SKIP_VARIABLE = "AGNES_SKIP_PRE_PR_GUARDS"
TIMEOUT_SECONDS = 540
WORKERS = "4"
BASE_REF = "origin/main"
SEPARATORS = frozenset({";", "&&", "||", "|", "&", "\n", "(", ")"})
SEPARATOR_CHARS = ";&|()\n"
PR_SUBCOMMANDS = frozenset({"create", "ready"})
PROTOTYPE_BRANCH_PREFIX = "proto/"
PROTOTYPE_PR_HINT = re.compile(r"\bgh\b.*\bpr\b", re.DOTALL)
PROTOTYPE_PR_ACTIONS = frozenset({"merge", "ready", "create", "new"})
PROTOTYPE_PR_CREATE = frozenset({"create", "new"})
PRINTERS = frozenset({"echo", "printf", ":", "true"})
LINE_CONTINUATION = re.compile(r"\\\r?\n")
PR_VALUE_FLAGS = frozenset(
    {"--title", "-t", "--body", "-b", "--body-file", "-F", "--base", "-B", "--head", "-H", "--label", "-l"}
    | {"--reviewer", "-r", "--assignee", "-a", "--milestone", "-m", "--project", "-p", "--template", "-T"}
    | {"--repo", "-R", "--subject", "--match-head-commit", "--author-email", "-A"}
)
GH_VALUE_FLAGS = frozenset({"-R", "--repo"})
WRAPPERS = frozenset({"env", "command", "exec", "time", "nohup"})
CACHE_NAME = "agnes-pre-pr-guards-passed"
TAIL_LINES = 60
SHELLS = frozenset({"bash", "sh", "zsh", "dash", "ksh"})
MAX_SHELL_DEPTH = 4
MAX_BASE_RECHECK = 20
BASE_TIMEOUT_SECONDS = 300


def _segments(command: str) -> list[list[str]]:
    lexer = shlex.shlex(command, posix=True, punctuation_chars=SEPARATOR_CHARS)
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:
        tokens = command.split()
    segments: list[list[str]] = [[]]
    for token in tokens:
        if token in SEPARATORS or (token and not token.strip(SEPARATOR_CHARS)):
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


def _gh_pr_invocation(rest: list[str]) -> tuple[str, list[str]] | None:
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
    if len(args) != 2 or args[0] != "pr" or args[1] not in PROTOTYPE_PR_ACTIONS:
        return None
    flags: list[str] = []
    tail = rest[index:]
    position = 0
    while position < len(tail):
        token = tail[position]
        if token in PR_VALUE_FLAGS:
            position += 2
            continue
        if token.startswith("-"):
            flags.append(token)
        position += 1
    return args[1], flags


@dataclass(frozen=True)
class PrTarget:
    action: str
    flags: list[str]
    target: str | None
    head: str | None
    repo: str | None
    directory: Path


def _option(tokens: list[str], names: tuple[str, ...]) -> str | None:
    for index, token in enumerate(tokens):
        if token in names and index + 1 < len(tokens):
            return tokens[index + 1]
        for name in names:
            if name.startswith("--") and token.startswith(f"{name}="):
                return token.split("=", 1)[1]
    return None


def _gh_pr_target(rest: list[str], directory: Path) -> PrTarget | None:
    invocation = _gh_pr_invocation(rest)
    if invocation is None:
        return None
    action = invocation[0]
    tail = rest[rest.index(action) + 1 :]
    target: str | None = None
    position = 0
    while position < len(tail):
        token = tail[position]
        if token in PR_VALUE_FLAGS:
            position += 2
            continue
        if not token.startswith("-") and target is None:
            target = token
        position += 1
    head = _option(tail, ("--head", "-H"))
    repo = _option(rest, ("--repo", "-R"))
    return PrTarget(action, invocation[1], target, head, repo, directory)


def _pr_targets(command: str, directory: Path, depth: int = 0) -> list[PrTarget]:
    if depth > MAX_SHELL_DEPTH:
        return []
    found: list[PrTarget] = []
    for segment in _segments(command):
        rest, _skip = _strip_prefix(segment)
        if not rest:
            continue
        program = os.path.basename(rest[0])
        if program in ("cd", "pushd") and len(rest) > 1:
            directory = (directory / os.path.expanduser(rest[1])).resolve()
        elif program in SHELLS:
            script = _shell_script(rest)
            if script is not None:
                found += _pr_targets(script, directory, depth + 1)
        elif program == "eval":
            found += _pr_targets(" ".join(rest[1:]), directory, depth + 1)
        elif program == "gh":
            target = _gh_pr_target(rest, directory)
            if target is not None:
                found.append(target)
    return found


def _pr_invocations(command: str, depth: int = 0) -> list[tuple[str, list[str]]]:
    if depth > MAX_SHELL_DEPTH:
        return []
    found: list[tuple[str, list[str]]] = []
    for segment in _segments(command):
        rest, _skip = _strip_prefix(segment)
        if not rest:
            continue
        program = os.path.basename(rest[0])
        if program in SHELLS:
            script = _shell_script(rest)
            if script is not None:
                found += _pr_invocations(script, depth + 1)
        elif program == "eval":
            found += _pr_invocations(" ".join(rest[1:]), depth + 1)
        elif program == "gh":
            invocation = _gh_pr_invocation(rest)
            if invocation is not None:
                found.append(invocation)
    return found


def _unparsed_pr_command(command: str, depth: int = 0) -> bool:
    if depth > MAX_SHELL_DEPTH:
        return True
    for segment in _segments(command):
        rest, _skip = _strip_prefix(segment)
        if not rest or os.path.basename(rest[0]) in PRINTERS:
            continue
        program = os.path.basename(rest[0])
        nested = _shell_script(rest) if program in SHELLS else " ".join(rest[1:]) if program == "eval" else None
        if nested is not None and _unparsed_pr_command(nested, depth + 1):
            return True
        names = [os.path.basename(token) for token in rest]
        if "gh" not in names:
            continue
        after = [token for token in names[names.index("gh") + 1 :] if not token.startswith("-")]
        if "pr" in after and any(token in PROTOTYPE_PR_ACTIONS for token in after[after.index("pr") + 1 :][:1]):
            return True
    return False


def _is_draft(flags: list[str]) -> bool:
    return any(flag in ("--draft", "--draft=true", "-d") for flag in flags)


def prototype_refusal(command: str, root: Path) -> str | None:
    if not PROTOTYPE_PR_HINT.search(command):
        return None
    branch = (_git(root, "rev-parse", "--abbrev-ref", "HEAD") or "").strip()
    if not branch.startswith(PROTOTYPE_BRANCH_PREFIX):
        return None
    command = LINE_CONTINUATION.sub(" ", command)
    invocations = _pr_invocations(command)
    for action, flags in invocations or ([("merge", [])] if _unparsed_pr_command(command) else []):
        if action in PROTOTYPE_PR_CREATE and _is_draft(flags):
            continue
        if action == "ready" and "--undo" in flags:
            continue
        return (
            f"{branch} is a prototype branch: it is never merged and never marked ready. A prototype is handed "
            "over as a running local Agnes and a handoff note; a frontend developer rebuilds it for production. "
            "If the person asked for a pull request to carry the prototype, open it with `gh pr create --draft`."
        )
    return None


def _ui_flow():
    import importlib.util

    spec = importlib.util.spec_from_file_location("ui_flow", Path(__file__).resolve().parent / "ui_flow.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("scripts/dev/ui_flow.py could not be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("ui_flow", module)
    spec.loader.exec_module(module)
    return module


def readies(command: str) -> bool:
    command = LINE_CONTINUATION.sub(" ", command)
    invocations = _pr_invocations(command)
    if not invocations and _unparsed_pr_command(command):
        return True
    for action, flags in invocations:
        if action in PROTOTYPE_PR_CREATE and not _is_draft(flags):
            return True
        if action == "ready" and "--undo" not in flags:
            return True
        if action == "merge" and "--disable-auto" not in flags:
            return True
    return False


def _is_release(action: str, flags: list[str]) -> bool:
    if action in PROTOTYPE_PR_CREATE:
        return not _is_draft(flags)
    if action == "ready":
        return "--undo" not in flags
    return action == "merge" and "--disable-auto" not in flags


@dataclass(frozen=True)
class PrHead:
    branch: str
    repo: str | None


GITHUB_REPO = re.compile(r"github\.com[:/]([^/\s]+/[^/\s]+?)(?:\.git)?/?$")


def checkout_repo(root: Path) -> str | None:
    found = GITHUB_REPO.search((_git(root, "remote", "get-url", "origin") or "").strip())
    return found.group(1).lower() if found else None


def pr_head(root: Path, target: str, repo: str | None = None) -> PrHead | None:
    if not (target.isdigit() or target.startswith(("http://", "https://", "#"))):
        return PrHead(target, repo.lower() if repo else None)
    scope = ["-R", repo] if repo else []
    query = '.headRefName + " " + .headRepositoryOwner.login + "/" + .headRepository.name'
    fields = "headRefName,headRepository,headRepositoryOwner"
    try:
        result = subprocess.run(
            ["gh", "pr", "view", target.lstrip("#"), *scope, "--json", fields, "-q", query],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    parts = result.stdout.split()
    return PrHead(parts[0], parts[1].lower()) if result.returncode == 0 and len(parts) == 2 else None


def _refused(code: str, why: str) -> str:
    return (
        f"UI flow: [{code}] {why}, so this command was not run. Change to that branch's checkout in a command of "
        "its own, then run it there without a number or --head, after `ui_flow.py status` says every step is met."
    )


def release_refusal(command: str, root: Path) -> str | None:
    branch = (_git(root, "rev-parse", "--abbrev-ref", "HEAD") or "").strip()
    mine = checkout_repo(root)
    for found in _pr_targets(LINE_CONTINUATION.sub(" ", command), root):
        if not _is_release(found.action, found.flags):
            continue
        top = (_git(found.directory, "rev-parse", "--show-toplevel") or "").strip()
        if not top or Path(top).resolve() != root.resolve():
            return _refused("wrong-checkout", f"the command moves to {found.directory} before releasing a pull request")
        if found.repo and found.repo.lower() != mine:
            return _refused("wrong-checkout", f"it releases a pull request of {found.repo}, not of {mine}")
        named = found.head if found.action in PROTOTYPE_PR_CREATE else found.target
        if named is None:
            continue
        owner, _sep, name = named.rpartition(":") if found.action in PROTOTYPE_PR_CREATE else ("", "", named)
        if owner and mine and owner.lower() != mine.split("/")[0]:
            return _refused("wrong-checkout", f"its head {named} is in another owner's repository")
        head = pr_head(root, name, found.repo)
        if head is None:
            return _refused("target-unknown", f"the branch of pull request {named} could not be found")
        if head.repo is not None and head.repo != mine:
            return _refused("wrong-checkout", f"pull request {named} comes from {head.repo}, not from {mine}")
        if head.branch != branch:
            return _refused("wrong-checkout", f"it releases {head.branch}, but this checkout is on {branch}")
    return None


def ui_flow_check(command: str, root: Path) -> tuple[int, str]:
    if not PROTOTYPE_PR_HINT.search(command) or not readies(command) or _git(root, "rev-parse", "--git-dir") is None:
        return 0, ""
    try:
        refusal = release_refusal(command, root)
        if refusal is not None:
            return 2, refusal
        return _flow_ready(_ui_flow(), root)
    except Exception as error:  # noqa: BLE001
        return 2, (
            f"UI flow: the check before a ready pull request failed ({error!r}), so this command was not run. "
            "Stop, report this to the person and propose a fix of the cause; do not work around it."
        )


def _flow_ready(flow, checkout: Path) -> tuple[int, str]:
    if flow.mode_of(checkout) != flow.IMPLEMENTATION:
        return 0, ""
    todos = flow.ready_todos(checkout)
    notes = [
        f"UI flow: {skip.path} was left out of the flow as non-visual ({skip.reason}); say so in the PR body."
        for skip in flow.skipped(checkout).values()
    ]
    tooling = flow.tooling_reason(checkout)
    if tooling is not None:
        notes.append(
            f"UI flow: rules, gates, agents or skills changed on this branch ({tooling}); say so in the PR body."
        )
    if not todos:
        return 0, "\n".join(notes)
    return 2, "\n".join(
        [
            f"UI flow: {checkout} changes UI and is not ready for review yet ({flow.SKILL}). Still to do:",
            *(f"- [{todo.code}] {todo.text}" for todo in todos),
            "A draft pull request is allowed meanwhile (`gh pr create --draft`). Put the note in the PR body under "
            '"Checked in the running app".',
            *notes,
        ]
    )


def decide(payload: dict, root: Path, environ: Mapping[str, str] | None = None) -> tuple[int, str]:
    environ = os.environ if environ is None else environ
    tool_input = payload.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str):
        return 0, ""
    refusal = prototype_refusal(command, root)
    if refusal is not None:
        return 2, refusal
    flow_code, flow_message = ui_flow_check(command, root)
    if flow_code != 0:
        return flow_code, flow_message
    code, message = guards_lane(command, root, environ)
    return code, "\n".join(part for part in (flow_message, message) if part)


def guards_lane(command: str, root: Path, environ: Mapping[str, str]) -> tuple[int, str]:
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
