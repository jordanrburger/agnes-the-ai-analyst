#!/usr/bin/env python3

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

PROTO_PREFIX = "proto/"
ANSWER_FILE = "agnes-prototype-mode"
ANSWERS = ("prototype", "implementation")
ALIASES = {"production": "implementation"}
SKILL = ".claude/skills/agnes-ui-flow/SKILL.md"
COMMAND = ".claude/commands/prototype.md"
SCRIPT = "scripts/dev/prototype_mode.py"
LAUNCH = ".claude/skills/verify-agnes-app/scripts/start.sh"
DOCTOR = ".claude/skills/verify-agnes-app/scripts/doctor.sh"
MAX_TOPIC = 40
BASE_CONFIG_KEY = "agnesprotobase"
USAGE = (
    "usage: prototype_mode.py status\n"
    "       prototype_mode.py active\n"
    "       prototype_mode.py remember prototype|implementation|forget\n"
    "       prototype_mode.py enter <topic words>\n"
    "       prototype_mode.py hook session-start|prompt < hook-input.json\n"
)


class GitError(RuntimeError):
    pass


def git(cwd: str, *args: str, check: bool = True) -> str:
    result = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, check=False)
    if check and result.returncode != 0:
        raise GitError(f"git {' '.join(args)}: {(result.stderr or result.stdout).strip()}")
    return result.stdout.strip() if result.returncode == 0 else ""


def head_and_common_dir(cwd: str) -> tuple[str, Path] | None:
    try:
        result = subprocess.run(
            ["git", "-C", cwd, "rev-parse", "--path-format=absolute", "--git-common-dir", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    lines = result.stdout.splitlines()
    if result.returncode != 0 or len(lines) != 2:
        return None
    return lines[1], Path(lines[0])


def answer_path(common_dir: Path) -> Path:
    return common_dir / ANSWER_FILE


def read_answer(common_dir: Path) -> str | None:
    try:
        value = answer_path(common_dir).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    value = ALIASES.get(value, value)
    return value if value in ANSWERS else None


def write_answer(common_dir: Path, value: str | None) -> None:
    path = answer_path(common_dir)
    if value is None:
        with contextlib.suppress(FileNotFoundError):
            path.unlink()
        return
    fd, tmp = tempfile.mkstemp(dir=common_dir, prefix=f".{ANSWER_FILE}.")
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(value + "\n")
    os.replace(tmp, path)


def slug(words: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", words).encode("ascii", "ignore").decode("ascii").lower()
    cut = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")[:MAX_TOPIC].strip("-")
    return cut or "prototype"


def proto_context(branch: str, start: bool) -> str:
    lead = (
        f"Prototype mode: this checkout is on `{branch}`, so every request in this session builds a clickable "
        "prototype in the local Agnes, never an implementation, and you ask no prototype-or-implementation question."
    )
    if start:
        return (
            f"{lead} Read `{SKILL}` before you build anything; it holds the order of work and the deliverable. "
            f"Local Agnes must be running first: `{LAUNCH}` (it returns on `launch: READY`), then `{DOCTOR}`."
        )
    return f"{lead} Rules: `{SKILL}`."


def ask_context() -> str:
    return (
        "Only if this request reads like a persona or product request (someone says who they are and what they "
        "want to see or do in Agnes, not how to change the code): before any work ask once, in the person's "
        'language, "Prototype (a clickable demo in your local Agnes) or implementation (a change that ships)?", '
        f"then record the answer with `python3 {SCRIPT} remember prototype` or `... remember implementation`. On "
        f"prototype continue as `{COMMAND}` says. Either way a UI change follows the flow in `{SKILL}`. Any other "
        "request: ignore this note and do not ask."
    )


def remembered_prototype_context() -> str:
    return (
        "On this machine persona and product requests are prototypes (a remembered answer). If this request reads "
        f"like one, do not ask: start as `{COMMAND}` says. Technical requests stay implementations. If the "
        f"person says they now want implementations, run `python3 {SCRIPT} remember implementation`."
    )


def context_for(event: str, cwd: str) -> str | None:
    found = head_and_common_dir(cwd)
    if found is None:
        return None
    branch, common_dir = found
    if branch.startswith(PROTO_PREFIX):
        return proto_context(branch, start=event == "session-start")
    if event != "prompt":
        return None
    answer = read_answer(common_dir)
    if answer == "implementation":
        return None
    return remembered_prototype_context() if answer == "prototype" else ask_context()


def hook_output(event: str, payload: dict) -> str:
    cwd = payload.get("cwd") if isinstance(payload.get("cwd"), str) else None
    context = context_for(event, cwd or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    if not context:
        return ""
    name = "SessionStart" if event == "session-start" else "UserPromptSubmit"
    return json.dumps({"hookSpecificOutput": {"hookEventName": name, "additionalContext": context}}) + "\n"


def default_base(cwd: str) -> str | None:
    remote_head = git(cwd, "symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD", check=False)
    for candidate in (remote_head, "origin/main", "main"):
        if candidate and git(cwd, "rev-parse", "-q", "--verify", f"{candidate}^{{commit}}", check=False):
            return candidate
    return None


def is_pushed(cwd: str, branch: str, base: str | None) -> bool:
    upstream = git(cwd, "rev-parse", "--abbrev-ref", "--symbolic-full-name", f"{branch}@{{u}}", check=False)
    if upstream and upstream != base:
        return True
    return bool(git(cwd, "for-each-ref", "--format=%(refname)", f"refs/remotes/*/{branch}", check=False))


def created_and_untouched(cwd: str, branch: str) -> bool:
    entries = git(cwd, "reflog", "show", "--format=%gs", f"refs/heads/{branch}", "--", check=False).splitlines()
    return len(entries) == 1 and entries[0].startswith("branch: Created from")


def commits_beyond(cwd: str, base: str | None) -> int:
    if base is None:
        return 0
    return int(git(cwd, "rev-list", "--count", f"{base}..HEAD") or "0")


def free_name(cwd: str, wanted: str) -> str:
    name, n = wanted, 1
    while git(cwd, "rev-parse", "-q", "--verify", f"refs/heads/{name}", check=False):
        n += 1
        name = f"{wanted}-{n}"
    return name


def is_linked_worktree(cwd: str) -> bool:
    git_dir = git(cwd, "rev-parse", "--path-format=absolute", "--git-dir")
    common = git(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return os.path.realpath(git_dir) != os.path.realpath(common)


def save_work_in_progress(cwd: str, topic: str) -> str:
    git(cwd, "add", "-A")
    files = git(cwd, "diff", "--cached", "--name-only").splitlines()
    git(cwd, "commit", "--no-verify", "-q", "-m", f"chore: save work in progress before prototype {topic}")
    return f"{git(cwd, 'rev-parse', '--short', 'HEAD')} ({len(files)} files: {', '.join(files)})"


def enter(cwd: str, words: str) -> tuple[int, list[str]]:
    branch = git(cwd, "symbolic-ref", "-q", "--short", "HEAD", check=False) or None
    if branch and branch.startswith(PROTO_PREFIX):
        return 0, [f"prototype: already on {branch}, continuing it; nothing created"]
    topic = slug(words)
    target = free_name(cwd, PROTO_PREFIX + topic)
    dirty = bool(git(cwd, "status", "--porcelain", "--untracked-files=normal"))
    base = default_base(cwd)
    default_branch = base.split("/", 1)[-1] if base else None
    feature = branch is not None and branch != default_branch
    ahead = commits_beyond(cwd, base) if feature else 0
    lines: list[str] = []
    if (
        feature
        and not dirty
        and is_linked_worktree(cwd)
        and not is_pushed(cwd, branch, base)
        and (ahead == 0 or created_and_untouched(cwd, branch))
    ):
        git(cwd, "branch", "-m", branch, target)
        git(cwd, "branch", "--unset-upstream", target, check=False)
        lines.append(f"prototype: renamed the empty worktree branch {branch} to {target}")
    elif feature and (dirty or ahead > 0):
        saved = save_work_in_progress(cwd, topic) if dirty else None
        git(cwd, "switch", "-q", "-c", target)
        what = f"saved uncommitted work on {branch} as commit {saved}, " if saved else ""
        lines.append(f"prototype: {what}created {target} from {branch}; {branch} is otherwise unchanged")
        if saved:
            lines.append("tell the person: The unfinished changes that were open here are saved; nothing was lost.")
    else:
        source = branch or git(cwd, "rev-parse", "--short", "HEAD")
        git(cwd, "switch", "-q", "-c", target)
        if dirty:
            saved = save_work_in_progress(cwd, topic)
            lines.append(
                f"prototype: created {target} from {source}, which stays unchanged, and saved the uncommitted work on {target} as commit {saved}"
            )
            lines.append("tell the person: The unfinished changes that were open here are saved; nothing was lost.")
        else:
            lines.append(f"prototype: created {target} from {source}")
    git(cwd, "config", f"branch.{target}.{BASE_CONFIG_KEY}", git(cwd, "rev-parse", "HEAD"))
    lines.append(
        f"next: start local Agnes with {LAUNCH} (it returns on launch: READY and leaves it running), then {DOCTOR}"
    )
    return 0, lines


def active(cwd: str) -> bool:
    found = head_and_common_dir(cwd)
    if found is None:
        return False
    branch, _common_dir = found
    return branch.startswith(PROTO_PREFIX)


def status(cwd: str) -> str:
    found = head_and_common_dir(cwd)
    if found is None:
        return "prototype mode: not a git checkout"
    branch, common_dir = found
    if branch.startswith(PROTO_PREFIX):
        return f"prototype mode: on ({branch})"
    answer = read_answer(common_dir)
    where = answer_path(common_dir)
    if answer == "prototype":
        return f"prototype mode: persona and product requests start a prototype (remembered in {where})"
    if answer == "implementation":
        return f"prototype mode: off, requests are implementations (remembered in {where})"
    return "prototype mode: not chosen yet; the agent asks once on a persona or product request"


def main(argv: list[str]) -> int:
    cwd = os.getcwd()
    if argv[1:] == ["status"]:
        print(status(cwd))
        return 0
    if argv[1:] == ["active"]:
        print(status(cwd))
        return 0 if active(cwd) else 1
    if len(argv) == 3 and argv[1] == "remember" and argv[2] in (*ANSWERS, *ALIASES, "forget"):
        found = head_and_common_dir(cwd)
        if found is None:
            sys.stderr.write("prototype_mode: not a git checkout\n")
            return 1
        answer = None if argv[2] == "forget" else ALIASES.get(argv[2], argv[2])
        if answer == "prototype" and found[0].startswith(PROTO_PREFIX):
            print(
                "prototype mode: nothing remembered. This checkout is already a prototype, and `remember` records "
                "only the person's answer to the prototype-or-implementation question, never a `/prototype` command."
            )
            return 0
        write_answer(found[1], answer)
        print(status(cwd))
        return 0
    if len(argv) >= 3 and argv[1] == "enter":
        try:
            code, lines = enter(cwd, " ".join(argv[2:]))
        except (GitError, ValueError) as error:
            print(f"prototype: FAILED {error}")
            return 1
        print("\n".join(lines))
        return code
    if len(argv) == 3 and argv[1] == "hook" and argv[2] in ("session-start", "prompt"):
        with contextlib.suppress(Exception):
            payload = json.loads(sys.stdin.read() or "{}")
            sys.stdout.write(hook_output(argv[2], payload if isinstance(payload, dict) else {}))
        return 0
    sys.stderr.write(USAGE)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
