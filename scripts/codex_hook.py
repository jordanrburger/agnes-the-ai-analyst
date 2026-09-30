#!/usr/bin/env python3
"""Codex hook dispatcher for this repository's .codex/hooks.json.

Codex reads project hooks from the MAIN checkout's .codex/hooks.json even in a
linked worktree, so that file only dispatches here. This script is resolved
from the session's git toplevel and therefore always runs the worktree's
version of the logic.

Subcommands (the Codex hook JSON arrives on stdin):

  post-tool-use  run scripts/post-edit-quality.sh on every file an apply_patch
                 added, updated or moved to -- Claude Code's PostToolUse quality
                 hook, once per file. Exit 2 with the failures on stderr is the
                 feedback channel Codex shows the model; what a passing run
                 printed (advisory findings, a skipped-check hint) goes out as
                 additionalContext with exit 0.
  pre-tool-use   add the body of each .claude/rules/*.md whose `paths` match a
                 patched file to the model's context, once per session.

Stdlib only, Python 3.9-compatible syntax: hooks run under whatever `python3`
is on PATH, not the project venv. A hook must never break a session, so every
unexpected input exits 0.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

_PATCH_TARGETS = ("*** Add File: ", "*** Update File: ", "*** Move to: ")
QUALITY_SCRIPT = os.path.join("scripts", "post-edit-quality.sh")
RULES_DIR = os.path.join(".claude", "rules")
STATE_DIR = Path(tempfile.gettempdir()) / "agnes-codex-rules"
_EVENTS = ("post-tool-use", "pre-tool-use")
MAX_FEEDBACK_CHARS = 8000
_MIN_CLIPPED_CHARS = 200  # a clipped message shorter than this no longer says what failed
_SEPARATOR = "\n\n"
_TRUNCATED = "\n[output truncated]"


def git_toplevel(cwd: str) -> str | None:
    """Realpath of the git toplevel containing cwd, or None outside a repository."""
    try:
        result = subprocess.run(
            ["git", "-C", cwd, "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False
        )
    except OSError:
        return None
    top = result.stdout.strip()
    return os.path.realpath(top) if result.returncode == 0 and top else None


def paths_from_patch(patch: str, cwd: str, root: str) -> list[str]:
    """Absolute paths an apply_patch adds, updates or moves to, limited to files inside root."""
    root = os.path.realpath(root)
    seen = set()
    out = []
    for line in patch.splitlines():
        for prefix in _PATCH_TARGETS:
            if not line.startswith(prefix):
                continue
            raw = line[len(prefix) :].strip()
            if not raw:
                continue
            path = os.path.realpath(os.path.join(cwd, raw))
            if path.startswith(root + os.sep) and path not in seen:
                seen.add(path)
                out.append(path)
    return out


def _patch_of(payload: dict) -> str:
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return ""
    command = tool_input.get("command")
    return command if isinstance(command, str) else ""


def _cwd_of(payload: dict, fallback: str) -> str:
    cwd = payload.get("cwd")
    return cwd if isinstance(cwd, str) and cwd else fallback


def run_quality(script: str, file_path: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [script],
        input=json.dumps({"tool_input": {"file_path": file_path}}),
        capture_output=True,
        text=True,
        check=False,
    )


def _output_of(result: subprocess.CompletedProcess) -> str:
    """Everything the quality script printed for one file: its own lines (stderr), then the tools' (stdout)."""
    return "\n".join(part.strip() for part in (result.stderr, result.stdout) if part and part.strip())


def _shares(lengths: list[int], room: int) -> list[int]:
    """Characters each message may use: whole when it fits, otherwise an equal part of what the short ones left."""
    shares = [0] * len(lengths)
    order = sorted(range(len(lengths)), key=lengths.__getitem__)
    left = max(room, 0)
    for position, index in enumerate(order):
        shares[index] = min(lengths[index], left // (len(order) - position))
        left -= shares[index]
    return shares


def _pack(messages: list[str], budget: int, what: str) -> str:
    """messages joined into at most budget characters, separators and markers included.

    A message that fits is kept whole; longer ones share the rest equally and
    end with a truncation marker. When there are too many for each clipped one
    to keep a useful share, the last ones are left out and counted in a note.
    """
    kept = list(messages)
    while kept:
        omitted = len(messages) - len(kept)
        tail = [f"[{omitted} more {what} not shown]"] if omitted else []
        room = budget - sum(len(note) for note in tail) - len(_SEPARATOR) * (len(kept) + len(tail) - 1)
        shares = _shares([len(message) for message in kept], room)
        if all(share == len(message) or share >= _MIN_CLIPPED_CHARS for message, share in zip(kept, shares)):
            parts = [
                message if share == len(message) else message[: share - len(_TRUNCATED)].rstrip() + _TRUNCATED
                for message, share in zip(kept, shares)
            ]
            return _SEPARATOR.join(parts + tail)
        kept.pop()
    note = f"[{len(messages)} {what} not shown]" if messages else ""
    return note if len(note) <= budget else ""


def post_tool_use(
    payload: dict, root: str, runner: Callable[[str, str], subprocess.CompletedProcess] = run_quality
) -> tuple[int, str]:
    """(exit code, feedback) for Codex: code 2 when any file failed a blocking check.

    The feedback also carries what passing runs printed (mypy and tsc findings, a
    "toolchain missing, check skipped" hint), so with code 0 it is advisory.
    """
    script = os.path.join(root, QUALITY_SCRIPT)
    if not os.access(script, os.X_OK):
        return 0, ""
    code = 0
    failures = []
    advisories = []
    for path in paths_from_patch(_patch_of(payload), _cwd_of(payload, root), root):
        if not os.path.isfile(path):
            continue
        result = runner(script, path)
        message = _output_of(result)
        if message:
            (failures if result.returncode else advisories).append(message)
        if result.returncode == 2:
            code = 2
        elif result.returncode != 0 and code == 0:
            code = result.returncode
    # Failures first, with the whole budget: an earlier file's long advisory
    # must never push out the diagnostics the model has to fix. Advisories get
    # what is left.
    blocking = _pack(failures, MAX_FEEDBACK_CHARS, "failing files")
    left = MAX_FEEDBACK_CHARS - len(blocking) - (len(_SEPARATOR) if blocking else 0)
    advisory = _pack(advisories, left, "advisory notes")
    return code, _SEPARATOR.join(part for part in (blocking, advisory) if part)


def parse_rule(text: str) -> tuple[list[str], str]:
    """(globs, body) of a rule whose frontmatter has a one-line JSON `paths` array; ([], text) otherwise."""
    if not text.startswith("---\n"):
        return [], text
    end = text.find("\n---\n", 3)
    if end == -1:
        return [], text
    globs = []
    for line in text[4:end].splitlines():
        if not line.startswith("paths:"):
            continue
        try:
            value = json.loads(line[len("paths:") :].strip())
        except ValueError:
            value = None
        if isinstance(value, list) and value and all(isinstance(g, str) for g in value):
            globs = value
    return globs, text[end + len("\n---\n") :].strip()


def load_rules(root: str) -> list[tuple[str, list[str], str]]:
    """(stem, globs, body) for every .claude/rules/*.md that declares its paths."""
    rules = []
    for path in sorted(Path(root, RULES_DIR).glob("*.md")):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        globs, body = parse_rule(text)
        if globs:
            rules.append((path.stem, globs, body))
    return rules


def _safe(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", value)[:120] or "_"


def pre_tool_use(payload: dict, root: str, state_dir: Path = STATE_DIR) -> str | None:
    """JSON for Codex adding each matching, not-yet-injected rule to the context; None when nothing applies."""
    paths = paths_from_patch(_patch_of(payload), _cwd_of(payload, root), root)
    relative = [os.path.relpath(p, root).replace(os.sep, "/") for p in paths]
    if not relative:
        return None
    session = payload.get("session_id")
    session = _safe(str(session)) if isinstance(session, str) and session else None
    blocks = []
    for stem, globs, body in load_rules(root):
        # fnmatch's `*` also matches `/`, so `web/src/**` and `web/src/*` behave alike
        # and `app/*.py` would match `app/api/x.py`; `**/x` does not match a root-level
        # `x`. Fine for today's single rule; normalize before adding a second rule with
        # a different shape.
        if not any(fnmatch.fnmatchcase(p, g) for p in relative for g in globs):
            continue
        marker = None if session is None else state_dir / f"{session}-{_safe(stem)}"
        if marker is not None and marker.exists():
            continue
        if marker is not None:
            try:
                state_dir.mkdir(parents=True, exist_ok=True)
                marker.touch()
            except OSError:
                pass
        blocks.append(f"Project rule `.claude/rules/{stem}.md` applies to {', '.join(globs)}:\n\n{body}")
    if not blocks:
        return None
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "\n\n".join(blocks)}})


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] not in _EVENTS:
        sys.stderr.write("usage: codex_hook.py post-tool-use|pre-tool-use < hook-input.json\n")
        return 1
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(payload, dict):
        return 0
    root = git_toplevel(_cwd_of(payload, os.getcwd()))
    if root is None:
        return 0
    if argv[1] == "post-tool-use":
        code, message = post_tool_use(payload, root)
        if message and code == 0:
            # Advisory: reaches the model as extra context without blocking the turn.
            advisory = {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": message}}
            sys.stdout.write(json.dumps(advisory) + "\n")
        elif message:
            sys.stderr.write(message + "\n")
        return code
    output = pre_tool_use(payload, root)
    if output:
        sys.stdout.write(output + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
