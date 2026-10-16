#!/usr/bin/env python3
from __future__ import annotations

import difflib
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

UI_ROOTS = ("web/src/", "app/web/templates/", "app/web/static/")
IGNORED_SUFFIXES = (".test.ts", ".test.tsx", ".stories.tsx", ".stories.ts", "routeTree.gen.ts", "schema.d.ts")
REQUIRED_READING = ("web/src/patterns/README.md", ".claude/skills/agnes-conventions/references/ui.md")
REVIEWER = "agnes-reviewer-ui"
STATE_DIR = Path(tempfile.gettempdir()) / "agnes-ui-review-gate"
BASE_CANDIDATES = ("origin/main", "main")
LISTED_PATHS = 20
SMALL_CHANGE_LINES = 20
PATCH_TARGETS = ("*** Add File: ", "*** Update File: ", "*** Move to: ")
NEW_FILE_PREFIX = "*** Add File: "
PATTERNS_DIR = "web/src/patterns/"
PATTERN_LADDER = ".claude/rules/frontend-patterns.md"


def is_ui_path(rel: str) -> bool:
    return rel.startswith(UI_ROOTS) and not rel.endswith(IGNORED_SUFFIXES)


def actor_of(payload: dict) -> str:
    agent_id = payload.get("agent_id")
    return agent_id if isinstance(agent_id, str) and agent_id else "main"


def _git(cwd: str, *args: str) -> str | None:
    try:
        result = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, check=False)
    except OSError:
        return None
    return result.stdout if result.returncode == 0 else None


def repo_root(cwd: str) -> Path | None:
    top = _git(cwd, "rev-parse", "--show-toplevel")
    return Path(top.strip()).resolve() if top and top.strip() else None


def relative_to_repo(path: str, root: Path) -> str | None:
    p = Path(path)
    if not p.is_absolute():
        return p.as_posix()
    try:
        return p.resolve().relative_to(root).as_posix()
    except ValueError:
        return None


def merge_base(root: Path) -> str | None:
    for candidate in BASE_CANDIDATES:
        out = _git(str(root), "merge-base", "HEAD", candidate)
        if out and out.strip():
            return out.strip()
    return None


def ui_changes(root: Path) -> tuple[list[str], str]:
    base = merge_base(root) or "HEAD"
    tracked = (_git(str(root), "diff", "--name-only", base, "--", *UI_ROOTS) or "").split()
    untracked = (_git(str(root), "ls-files", "--others", "--exclude-standard", "--", *UI_ROOTS) or "").split()
    paths = sorted({p for p in [*tracked, *untracked] if is_ui_path(p)})
    digest = hashlib.sha256()
    for rel in paths:
        digest.update(rel.encode())
        file = root / rel
        digest.update(file.read_bytes() if file.is_file() else b"<deleted>")
    return paths, digest.hexdigest() if paths else ""


def read_text(path: Path) -> str:
    try:
        return path.read_text(errors="replace") if path.is_file() else ""
    except OSError:
        return ""


def base_text(root: Path, base: str, rel: str) -> str | None:
    return _git(str(root), "show", f"{base}:{rel}")


def snapshot(root: Path, paths: list[str]) -> dict[str, str]:
    return {rel: read_text(root / rel) for rel in paths}


def lines_changed(old: str, new: str) -> int:
    diff = difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0)
    return sum(1 for line in diff if line[:1] in "+-" and not line.startswith(("+++", "---")))


def change_since_review(root: Path, paths: list[str], reviewed: dict[str, str] | None) -> tuple[int, list[str]]:
    base = merge_base(root) or "HEAD"
    total = 0
    new_files = []
    for rel in sorted({*paths, *(reviewed or {})}):
        current = read_text(root / rel)
        if reviewed is not None and rel in reviewed:
            before = reviewed[rel]
        else:
            at_base = base_text(root, base, rel)
            if at_base is None:
                if (root / rel).is_file():
                    new_files.append(rel)
                continue
            before = at_base
        total += lines_changed(before, current)
    return total, new_files


def state_path(session_id: str) -> Path:
    safe = "".join(c for c in session_id if c.isalnum() or c in "-_") or "unknown"
    return STATE_DIR / f"{safe}.json"


def load_state(session_id: str) -> dict:
    try:
        return json.loads(state_path(session_id).read_text())
    except (OSError, ValueError):
        return {}


def save_state(session_id: str, state: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    state_path(session_id).write_text(json.dumps(state))


def missing_reading(state: dict, actor: str) -> list[str]:
    done = set(state.get("read", {}).get(actor, []))
    return [doc for doc in REQUIRED_READING if doc not in done]


def patch_targets(patch: str) -> list[str]:
    return [
        line[len(prefix) :].strip()
        for line in patch.splitlines()
        for prefix in PATCH_TARGETS
        if line.startswith(prefix) and line[len(prefix) :].strip()
    ]


def edited_paths(tool_input: dict, root: Path, cwd: str) -> list[str]:
    file_path = tool_input.get("file_path")
    command = tool_input.get("command")
    raw = [file_path] if isinstance(file_path, str) else []
    if isinstance(command, str):
        raw += [str(Path(cwd) / target) for target in patch_targets(command)]
    return [rel for rel in (relative_to_repo(path, root) for path in raw) if rel is not None]


def new_pattern_files(tool_input: dict, root: Path, cwd: str) -> list[str]:
    file_path = tool_input.get("file_path")
    command = tool_input.get("command")
    raw = [file_path] if isinstance(file_path, str) and not Path(file_path).exists() else []
    if isinstance(command, str):
        raw += [
            str(Path(cwd) / line[len(NEW_FILE_PREFIX) :].strip())
            for line in command.splitlines()
            if line.startswith(NEW_FILE_PREFIX) and line[len(NEW_FILE_PREFIX) :].strip()
        ]
    rels = (relative_to_repo(path, root) for path in raw)
    return [rel for rel in rels if rel is not None and rel.startswith(PATTERNS_DIR) and is_ui_path(rel)]


def new_pattern_decision(paths: list[str], state: dict, codex: bool) -> dict | None:
    if not paths:
        return None
    listed = ", ".join(paths)
    if not codex:
        reason = (
            f"Creating {listed} adds a new shared pattern. That needs the person's explicit approval: approve only "
            f"after the agent has shown which existing patterns it tried and why use, compose and extend "
            f"({PATTERN_LADDER}) do not work, and which pages will use the new one."
        )
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "ask",
                "permissionDecisionReason": reason,
            }
        }
    asked = state.setdefault("pattern_asked", [])
    pending = [p for p in paths if p not in asked]
    if not pending:
        return None
    asked.extend(pending)
    reason = (
        f"Creating {listed} adds a new shared pattern, which needs the person's explicit approval. Stop and give "
        f"them a proposal: the need, the catalogue rows you tried and why use, compose and extend "
        f"({PATTERN_LADDER}) fall short, and the pages that will use it. Retry only after they say yes."
    )
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def reads_in_command(command: str) -> list[str]:
    return [doc for doc in REQUIRED_READING if doc in command]


def pre_edit_decision(rel: str | None, state: dict, actor: str) -> dict | None:
    if rel is None or not is_ui_path(rel):
        return None
    missing = missing_reading(state, actor)
    if not missing:
        return None
    reason = (
        f"UI work starts from the shared patterns. Before editing {rel}, read "
        + " and ".join(f"`{doc}`" for doc in missing)
        + " in full, build every part of the change from the patterns they name, then retry this edit."
    )
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def record_read(rel: str | None, state: dict, actor: str) -> bool:
    if rel not in REQUIRED_READING:
        return False
    reads = state.setdefault("read", {}).setdefault(actor, [])
    if rel in reads:
        return False
    reads.append(rel)
    return True


def stop_decision(
    paths: list[str],
    digest: str,
    state: dict,
    stop_hook_active: bool,
    changed_lines: int = SMALL_CHANGE_LINES,
    new_files: list[str] | None = None,
) -> dict | None:
    if not paths or stop_hook_active or state.get("reviewed") == digest:
        return None
    if changed_lines < SMALL_CHANGE_LINES and not new_files:
        return None
    listed = "\n".join(f"- {p}" for p in paths[:LISTED_PATHS])
    more = f"\n- and {len(paths) - LISTED_PATHS} more" if len(paths) > LISTED_PATHS else ""
    reason = (
        "UI files changed since the last UI review:\n"
        f"{listed}{more}\n"
        f"Before finishing, run the `{REVIEWER}` agent on the working tree (committed and uncommitted changes "
        "against the merge base with main). Fix every finding that cites a rule; for anything you leave, tell "
        "the user what it is and why."
    )
    return {"decision": "block", "reason": reason}


def handle(event: str, payload: dict) -> dict | None:
    raw_cwd = payload.get("cwd")
    cwd = raw_cwd if isinstance(raw_cwd, str) else "."
    root = repo_root(cwd)
    session_id = payload.get("session_id")
    if root is None or not isinstance(session_id, str):
        return None
    state = load_state(session_id)
    if "reviewed" not in state:
        start_paths, start_digest = ui_changes(root)
        state["reviewed"] = start_digest
        state["reviewed_files"] = snapshot(root, start_paths)
        save_state(session_id, state)
    raw_input = payload.get("tool_input")
    tool_input: dict = raw_input if isinstance(raw_input, dict) else {}
    file_path = tool_input.get("file_path")
    rel = relative_to_repo(file_path, root) if isinstance(file_path, str) else None
    actor = actor_of(payload)

    if event in ("pre-edit", "codex-pre-edit"):
        decisions = (pre_edit_decision(path, state, actor) for path in edited_paths(tool_input, root, cwd))
        refused = next((d for d in decisions if d is not None), None)
        if refused is not None:
            return refused
        codex = event == "codex-pre-edit"
        decision = new_pattern_decision(new_pattern_files(tool_input, root, cwd), state, codex)
        if codex and decision is not None:
            save_state(session_id, state)
        return decision
    if event in ("post-read", "post-shell"):
        command = tool_input.get("command")
        reads = reads_in_command(command) if event == "post-shell" and isinstance(command, str) else [rel]
        recorded = [doc for doc in reads if record_read(doc, state, actor)]
        if recorded:
            save_state(session_id, state)
        return None
    if event == "subagent-stop":
        if str(payload.get("agent_type", "")).endswith(REVIEWER):
            paths, digest = ui_changes(root)
            state["reviewed"] = digest
            state["reviewed_files"] = snapshot(root, paths)
            save_state(session_id, state)
        return None
    if event == "stop":
        paths, digest = ui_changes(root)
        if not paths or state.get("reviewed") == digest:
            return None
        changed, new_files = change_since_review(root, paths, state.get("reviewed_files"))
        return stop_decision(paths, digest, state, bool(payload.get("stop_hook_active")), changed, new_files)
    return None


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        return 0
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        decision = handle(argv[1], payload if isinstance(payload, dict) else {})
    except (OSError, ValueError, TypeError):
        return 0
    if decision is not None:
        sys.stdout.write(json.dumps(decision))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
