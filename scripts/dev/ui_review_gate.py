#!/usr/bin/env python3
from __future__ import annotations

import difflib
import fcntl
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

UI_ROOTS = ("web/src/", "app/web/templates/", "app/web/static/")
NOT_UI_PREFIXES = ("app/web/static/vendor/", "app/web/static/icons/", "web/src/api/")
IGNORED_SUFFIXES = (".test.ts", ".test.tsx", ".stories.tsx", ".stories.ts", "routeTree.gen.ts", "schema.d.ts")
BINARY_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".svg", ".woff", ".woff2", ".ttf", ".map", ".md")
CATALOGUE = "web/src/patterns/README.md"
PLAYBOOK = ".claude/skills/agnes-conventions/references/ui.md"
JINJA_PLAYBOOK = ".claude/skills/agnes-conventions/references/web-page.md"
REVIEWER = "agnes-reviewer-ui"
JOURNEY_BRIEF = "Journey walkthrough"
APP_REVIEWERS = ("agnes-app-reviewer", "agnes-prototype-reviewer")
REVIEWER_AGENTS = (REVIEWER, *APP_REVIEWERS)
_REVIEWER_NAMES = "|".join(re.escape(name) for name in REVIEWER_AGENTS)
REVIEWER_BRIEF = re.compile(
    rf"\bYou are (?:the |an? )?[`*\"']*(?:{_REVIEWER_NAMES})\b|agents/(?:{_REVIEWER_NAMES})\.(?:md|toml)\b"
)
STATE_DIR = Path(tempfile.gettempdir()) / "agnes-ui-review-gate"
BLOB_DIR = STATE_DIR / "blobs"
CACHED = "c:"
IN_GIT = "g:"
STATE_MAX_AGE_SECONDS = 7 * 24 * 3600
SHELL_SNAPSHOT_MAX_AGE_SECONDS = 6 * 3600
BASE_CANDIDATES = ("origin/main", "main", "origin/HEAD", "@{upstream}")
LISTED_PATHS = 20
SMALL_CHANGE_LINES = 20
PATCH_TARGETS = ("*** Add File: ", "*** Update File: ", "*** Move to: ")
NEW_FILE_PREFIX = "*** Add File: "
DELETE_FILE_PREFIX = "*** Delete File: "
PATTERNS_DIR = "web/src/patterns/"
PATTERN_FIXTURES = "web/src/patterns/fixtures/"
STATUS_VOCABULARY = "web/src/patterns/statusWords.ts"
PATTERN_LADDER = ".claude/rules/frontend-patterns.md"
UI_FLOW = Path(__file__).resolve().parent / "ui_flow.py"


def is_ui_path(rel: str) -> bool:
    return (
        rel.startswith(UI_ROOTS)
        and not rel.startswith(NOT_UI_PREFIXES)
        and not rel.endswith(IGNORED_SUFFIXES)
        and not rel.lower().endswith(BINARY_SUFFIXES)
    )


def required_reading(rel: str) -> tuple[str, ...]:
    return (CATALOGUE, PLAYBOOK) if rel.startswith("web/src/") else (PLAYBOOK, JINJA_PLAYBOOK)


def actor_of(payload: dict) -> str:
    agent_id = payload.get("agent_id")
    return agent_id if isinstance(agent_id, str) and agent_id else "main"


def _git(cwd: str, *args: str, stdin: str | None = None) -> str | None:
    try:
        result = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, check=False, input=stdin)
    except OSError:
        return None
    return result.stdout if result.returncode == 0 else None


def repo_root(cwd: str) -> Path | None:
    top = _git(cwd, "rev-parse", "--show-toplevel")
    return Path(top.strip()).resolve() if top and top.strip() else None


def branch_key(root: Path) -> str:
    branch = (_git(str(root), "rev-parse", "--abbrev-ref", "HEAD") or "HEAD").strip()
    return hashlib.sha256(f"{root}\0{branch}".encode()).hexdigest()[:24]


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


def blob_of_file(root: Path, rel: str) -> str | None:
    try:
        content = (root / rel).read_bytes()
    except OSError:
        return None
    digest = hashlib.sha256(content).hexdigest()
    cached = BLOB_DIR / digest
    if not cached.is_file():
        BLOB_DIR.mkdir(parents=True, exist_ok=True)
        tmp = BLOB_DIR / f"{digest}.{os.getpid()}.tmp"
        tmp.write_bytes(content)
        os.replace(tmp, cached)
    else:
        os.utime(cached)
    return f"{CACHED}{digest}"


def blob_at(root: Path, rev: str, rel: str) -> str | None:
    out = _git(str(root), "rev-parse", "--verify", "--quiet", f"{rev}:{rel}")
    return f"{IN_GIT}{out.strip()}" if out and out.strip() else None


def text_of(root: Path, ref: str | None) -> str:
    if not ref:
        return ""
    if ref.startswith(CACHED):
        try:
            return (BLOB_DIR / ref[len(CACHED) :]).read_text(errors="replace")
        except OSError:
            return ""
    sha = ref.removeprefix(IN_GIT)
    return _git(str(root), "cat-file", "-p", sha) or ""


def lines_between(root: Path, old: str | None, new: str | None) -> int:
    if old == new:
        return 0
    matcher = difflib.SequenceMatcher(
        None, text_of(root, old).splitlines(), text_of(root, new).splitlines(), autojunk=False
    )
    return sum((i2 - i1) + (j2 - j1) for tag, i1, i2, j1, j2 in matcher.get_opcodes() if tag != "equal")


def cached_ref_alive(ref: str | None) -> bool:
    if not ref or not ref.startswith(CACHED):
        return True
    cached = BLOB_DIR / ref[len(CACHED) :]
    if not cached.is_file():
        return False
    try:
        os.utime(cached)
    except OSError:
        return False
    return True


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


def deleted_paths(tool_input: dict, root: Path, cwd: str) -> list[str]:
    command = tool_input.get("command")
    if not isinstance(command, str):
        return []
    raw = [
        str(Path(cwd) / line[len(DELETE_FILE_PREFIX) :].strip())
        for line in command.splitlines()
        if line.startswith(DELETE_FILE_PREFIX) and line[len(DELETE_FILE_PREFIX) :].strip()
    ]
    return [rel for rel in (relative_to_repo(path, root) for path in raw) if rel is not None]


def new_files_in(tool_input: dict, root: Path, cwd: str) -> list[str]:
    file_path = tool_input.get("file_path")
    command = tool_input.get("command")
    raw = [file_path] if isinstance(file_path, str) and not Path(file_path).exists() else []
    if isinstance(command, str):
        raw += [
            str(Path(cwd) / line[len(NEW_FILE_PREFIX) :].strip())
            for line in command.splitlines()
            if line.startswith(NEW_FILE_PREFIX) and line[len(NEW_FILE_PREFIX) :].strip()
        ]
    return [rel for rel in (relative_to_repo(path, root) for path in raw) if rel is not None]


def is_new_pattern_component(rel: str) -> bool:
    return (
        rel.startswith(PATTERNS_DIR)
        and not rel.startswith(PATTERN_FIXTURES)
        and rel.endswith(".tsx")
        and is_ui_path(rel)
    )


def digest_of(root: Path, rel: str) -> str | None:
    try:
        return hashlib.sha256((root / rel).read_bytes()).hexdigest()
    except OSError:
        return None


def dirty_ui(root: Path) -> dict[str, str | None]:
    tracked = _git(str(root), "diff", "--name-only", "HEAD", "--", *UI_ROOTS) or ""
    untracked = _git(str(root), "ls-files", "--others", "--exclude-standard", "--", *UI_ROOTS) or ""
    paths = sorted({line for line in (tracked + "\n" + untracked).splitlines() if is_ui_path(line)})
    return {rel: digest_of(root, rel) for rel in paths}


def head_of(root: Path) -> str:
    return (_git(str(root), "rev-parse", "HEAD") or "").strip()


def staged_ui(root: Path) -> dict[str, str]:
    raw = _git(str(root), "diff", "--cached", "--raw", "--no-abbrev", "HEAD", "--", *UI_ROOTS) or ""
    rows = (line.split("\t", 1) for line in raw.splitlines() if "\t" in line)
    return {rel: f"{IN_GIT}{meta.split()[3]}" for meta, rel in rows if len(meta.split()) >= 4 and is_ui_path(rel)}


def shell_snapshot(root: Path) -> dict:
    return {
        "root": str(root),
        "head": head_of(root),
        "files": dirty_ui(root),
        "staged": staged_ui(root),
        "at": time.time(),
    }


def digest_at(root: Path, rev: str, rel: str) -> str | None:
    try:
        shown = subprocess.run(["git", "-C", str(root), "show", f"{rev}:{rel}"], capture_output=True, check=False)
    except OSError:
        return None
    return hashlib.sha256(shown.stdout).hexdigest() if shown.returncode == 0 else None


def moved_ui(root: Path, old: str, new: str) -> list[str]:
    names = _git(str(root), "diff", "--name-only", old, new, "--", *UI_ROOTS) or ""
    return [line for line in names.splitlines() if is_ui_path(line)]


def restored(root: Path, old: str, rel: str, later: str | None) -> bool:
    return bool(old) and later == digest_at(root, old, rel)


def own_commit(root: Path, old: str, new: str, started: float) -> bool:
    shown = (_git(str(root), "show", "-s", "--format=%P %ct", new) or "").split()
    return len(shown) == 2 and shown[0] == old and shown[1].isdigit() and int(shown[1]) >= int(started)


def shell_changes(root: Path, before: dict, now: dict, by_tool: dict) -> dict[str, bool]:
    was = before.get("files")
    if before.get("root") != now["root"] or not isinstance(was, dict):
        return {}
    old, new, has = str(before.get("head", "")), now["head"], now["files"]
    since = before.get("at")
    started = since if isinstance(since, (int, float)) else 0.0
    moved = moved_ui(root, old, new) if old and new and old != new else []
    committed_here = bool(moved) and own_commit(root, old, new, started)
    kept = before.get("staged")
    staged: dict = kept if isinstance(kept, dict) else {}
    changed: dict[str, bool] = {}
    for rel in sorted({*was, *has, *moved}):
        edited_at = by_tool.get(rel)
        if isinstance(edited_at, (int, float)) and edited_at >= started:
            continue
        saved_here = committed_here and rel in moved and staged.get(rel) != blob_at(root, new, rel)
        committed = digest_at(root, new, rel) if saved_here else None
        if saved_here and (rel not in was or was[rel] != committed):
            changed[rel] = digest_at(root, old, rel) is None or rel == STATUS_VOCABULARY
        elif rel in was or rel in has:
            earlier = was[rel] if rel in was else digest_at(root, old, rel)
            later = has[rel] if rel in has else digest_at(root, new, rel)
            if earlier != later:
                changed[rel] = not restored(root, old, rel, later) and (earlier is None or rel == STATUS_VOCABULARY)
    return changed


def shell_key(payload: dict) -> str:
    key = payload.get("tool_use_id")
    return key if isinstance(key, str) and key else "last"


def stale_shells(open_shells: dict) -> list[str]:
    cutoff = time.time() - SHELL_SNAPSHOT_MAX_AGE_SECONDS
    return [k for k, v in open_shells.items() if not isinstance(v, dict) or not v.get("at", 0) >= cutoff]


def note_shell_changes(session_name: str, branch_name: str, changed: dict[str, bool]) -> None:
    with locked_state(session_name) as session:
        session["turn_touched"] = True
        session["ui_edited"] = True
    with locked_state(branch_name) as branch:
        pending = _list(branch, "pending")
        pending.extend(p for p in changed if p not in pending)


def unfinished_shell_changes(root: Path, session_name: str) -> dict[str, bool]:
    with locked_state(session_name) as session:
        open_shells = dict(_dict(session, "shell_open"))
        by_tool = dict(_dict(session, "tool_edited"))
        session["shell_open"] = {}
    if not open_shells:
        return {}
    now = shell_snapshot(root)
    changed: dict[str, bool] = {}
    for before in open_shells.values():
        if isinstance(before, dict):
            changed.update(shell_changes(root, before, now, by_tool))
    return changed


def reads_in_command(command: str) -> list[str]:
    return [doc for doc in (CATALOGUE, PLAYBOOK, JINJA_PLAYBOOK) if doc in command]


def _safe(value: str) -> str:
    return "".join(c for c in value if c.isalnum() or c in "-_") or "unknown"


def prune_old_state() -> None:
    try:
        cutoff = time.time() - STATE_MAX_AGE_SECONDS
        if BLOB_DIR.is_dir():
            for blob in BLOB_DIR.iterdir():
                if blob.stat().st_mtime < cutoff:
                    blob.unlink(missing_ok=True)
        for entry in STATE_DIR.iterdir():
            if not entry.is_file() or entry.stat().st_mtime >= cutoff:
                continue
            if entry.suffix != ".lock":
                entry.unlink(missing_ok=True)
                continue
            with open(entry, "a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    continue
                entry.unlink(missing_ok=True)
    except OSError:
        pass


def has_state(name: str) -> bool:
    return (STATE_DIR / f"{_safe(name)}.json").is_file()


@contextmanager
def locked_state(name: str) -> Iterator[dict]:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    path = STATE_DIR / f"{_safe(name)}.json"
    with open(STATE_DIR / f"{_safe(name)}.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            raw = json.loads(path.read_text()) if path.is_file() else {}
        except (OSError, ValueError):
            raw = {}
        state = raw if isinstance(raw, dict) else {}
        before = json.dumps(state, sort_keys=True)
        yield state
        if json.dumps(state, sort_keys=True) != before:
            tmp = path.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_text(json.dumps(state))
            os.replace(tmp, path)


def _list(state: dict, key: str) -> list:
    value = state.get(key)
    if not isinstance(value, list):
        value = []
        state[key] = value
    return value


def _dict(state: dict, key: str) -> dict:
    value = state.get(key)
    if not isinstance(value, dict):
        value = {}
        state[key] = value
    return value


def reads_of(session: dict, actor: str) -> list[str]:
    by_actor = _dict(session, "read")
    reads = by_actor.get(actor)
    if not isinstance(reads, list):
        reads = []
        by_actor[actor] = reads
    return reads


def deny(reason: str) -> dict:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def ask(reason: str) -> dict:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "ask",
            "permissionDecisionReason": reason,
        }
    }


def reading_decision(rel: str, reads: list[str]) -> dict | None:
    missing = [doc for doc in required_reading(rel) if doc not in reads]
    if not missing:
        return None
    return deny(
        f"UI work starts from the shared patterns. Before editing {rel}, read "
        + " and ".join(f"`{doc}`" for doc in missing)
        + " in full (the Read tool, or cat/sed on that path), build the change from the patterns they name, "
        "then retry this edit."
    )


def approval_steps(changed: dict[str, bool]) -> list[str]:
    created = [rel for rel, new in changed.items() if new and is_new_pattern_component(rel)]
    needs = [f"{', '.join(created)}: creates a new shared pattern"] if created else []
    if changed.get(STATUS_VOCABULARY):
        needs.append(f"{STATUS_VOCABULARY}: changes the shared status words")
    if not needs:
        return []
    return [
        "; ".join(needs) + ". That needs the person's explicit approval, which the shell skipped: stop and give them "
        f"a proposal now (the need, what you tried and why use, compose and extend ({PATTERN_LADDER}) fall short, "
        "the pages that will use it), and revert that change unless they say yes."
    ]


def shell_edit_steps(root: Path, changed: dict[str, bool], reads: list[str]) -> list[str]:
    missing = sorted({doc for rel in changed for doc in required_reading(rel) if doc not in reads})
    steps = ["Read " + " and ".join(f"`{doc}`" for doc in missing) + " in full."] if missing else []
    entry = ui_flow().pre_edit_reason(root, list(changed))
    return steps + ([entry] if entry else []) + approval_steps(changed)


def shell_edit_notice(changed: dict[str, bool], steps: list[str]) -> dict:
    listed = ", ".join(list(changed)[:LISTED_PATHS])
    text = (
        f"This command changed UI source outside the edit tool: {listed}. A UI change made from the shell is held "
        "to the same steps as an edit, and this session is now checked as UI work when it stops. Change UI files "
        "with the edit tool, so the gate can check a change before it lands."
    )
    if steps:
        text += " Do these before any further UI change: " + " ".join(steps)
    return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": text}}


def approval_decision(paths: list[str], asked: list[str], codex: bool, what: str) -> dict | None:
    if not paths:
        return None
    listed = ", ".join(paths)
    if not codex:
        return ask(
            f"{listed}: {what}. That needs the person's explicit approval: approve only after the agent has said "
            f"which existing patterns or words it tried and why use, compose and extend ({PATTERN_LADDER}) "
            "do not work."
        )
    pending = [p for p in paths if p not in asked]
    if not pending:
        return None
    asked.extend(pending)
    return deny(
        f"{listed}: {what}, which needs the person's explicit approval. Stop and give them a proposal: the need, "
        f"what you tried and why use, compose and extend ({PATTERN_LADDER}) fall short, and the pages that will "
        "use it. Retry only after they say yes."
    )


def pending_change(root: Path, pending: list[str], reviewed: dict) -> tuple[int, list[str]]:
    base = merge_base(root) or "HEAD"
    total = 0
    new_files = []
    for rel in pending:
        if rel in reviewed and not cached_ref_alive(reviewed.get(rel)):
            new_files.append(rel)
            continue
        known = rel in reviewed
        before = reviewed.get(rel) if known else blob_at(root, base, rel)
        current = blob_of_file(root, rel)
        if before is None and current is not None and not known:
            new_files.append(rel)
            continue
        total += lines_between(root, before, current)
    return total, new_files


def stop_decision(
    turn_touched: bool,
    pending: list[str],
    stop_hook_active: bool,
    changed_lines: int,
    new_files: list[str],
) -> dict | None:
    if not turn_touched or not pending or stop_hook_active:
        return None
    if changed_lines < SMALL_CHANGE_LINES and not new_files:
        return None
    listed = "\n".join(f"- {p}" for p in pending[:LISTED_PATHS])
    more = f"\n- and {len(pending) - LISTED_PATHS} more" if len(pending) > LISTED_PATHS else ""
    reason = (
        "UI files changed since the last UI review:\n"
        f"{listed}{more}\n"
        f"Before finishing, run the `{REVIEWER}` agent as a subagent on these changes (committed and uncommitted, "
        "against the merge base with main). Fix every finding that cites a rule; for anything you leave, tell the "
        "person what it is and why."
    )
    return {"decision": "block", "reason": reason}


def mark_reviewed(root: Path, branch: dict, seen: dict | None = None) -> None:
    reviewed = _dict(branch, "reviewed")
    still_pending = []
    for rel in _list(branch, "pending"):
        current = blob_of_file(root, rel)
        reviewed[rel] = seen[rel] if seen is not None and rel in seen else current
        if reviewed[rel] != current:
            still_pending.append(rel)
    branch["pending"] = still_pending


class FlowUnavailable(RuntimeError):
    pass


def ui_flow():
    spec = importlib.util.spec_from_file_location("ui_flow", UI_FLOW)
    if spec is None or spec.loader is None:
        raise FlowUnavailable(f"{UI_FLOW} could not be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("ui_flow", module)
    try:
        spec.loader.exec_module(module)
    except Exception as error:
        raise FlowUnavailable(f"{UI_FLOW} failed to load: {error!r}") from error
    return module


def is_person_prompt(payload: dict) -> bool:
    prompt = payload.get("prompt")
    if not isinstance(prompt, str) or payload.get("wakeupSource") or actor_of(payload) != "main":
        return False
    return not prompt.lstrip().startswith("<") and not REVIEWER_BRIEF.search(prompt)


def flow_stop(root: Path, branch_name: str, session_edited_ui: bool) -> dict | None:
    flow = ui_flow()
    if not session_edited_ui:
        return None
    stamp = flow.change_stamp(root)
    if stamp is None:
        return None
    with locked_state(branch_name) as branch:
        if branch.get("flow_released") == stamp:
            return None
        held = branch.get("flow_holds")
        holds = held if isinstance(held, int) and branch.get("flow_held_stamp") == stamp else 0
        last = branch.get("flow_held_at")
        waited = not isinstance(last, (int, float)) or time.time() - last >= flow.HOLD_SPACING_SECONDS
        if holds >= flow.MAX_HOLDS and waited:
            branch["flow_released"] = stamp
            branch["flow_holds"] = 0
            return {"systemMessage": flow.unmet_summary(root)}
        reason = flow.stop_reason(root, last_hold=holds + 1 >= flow.MAX_HOLDS)
        if reason is None:
            branch["flow_holds"] = 0
            return None
        if waited or holds == 0:
            branch["flow_holds"] = holds + 1
            branch["flow_held_at"] = time.time()
        branch["flow_held_stamp"] = stamp
    return {"decision": "block", "reason": reason}


def is_reviewer(payload: dict) -> bool:
    return str(payload.get("agent_type", "")).endswith(REVIEWER)


def handle(event: str, payload: dict) -> dict | None:
    raw_cwd = payload.get("cwd")
    cwd = raw_cwd if isinstance(raw_cwd, str) else "."
    root = repo_root(cwd)
    session_id = payload.get("session_id")
    if root is None or not isinstance(session_id, str) or not session_id:
        return None
    raw_input = payload.get("tool_input")
    tool_input: dict = raw_input if isinstance(raw_input, dict) else {}
    actor = actor_of(payload)
    session_name = f"session-{session_id}"
    branch_name = f"branch-{branch_key(root)}"

    if event == "prompt":
        if is_person_prompt(payload):
            ui_flow().reset_review_rounds(root)
        return None

    if event == "pre-agent":
        agent = str(tool_input.get("subagent_type", ""))
        reviews_a_change = agent.endswith(APP_REVIEWERS) and not str(tool_input.get("prompt", "")).lstrip().startswith(
            JOURNEY_BRIEF
        )
        refusal = ui_flow().review_round_refusal(root) if reviews_a_change else None
        return deny(refusal) if refusal else None

    if event == "pre-shell":
        before = shell_snapshot(root)
        with locked_state(session_name) as session:
            open_shells = _dict(session, "shell_open")
            for key in stale_shells(open_shells):
                del open_shells[key]
            open_shells[shell_key(payload)] = before
        return None

    if event in ("post-read", "post-shell"):
        if event == "post-shell":
            command = tool_input.get("command")
            docs = reads_in_command(command) if isinstance(command, str) else []
        else:
            file_path = tool_input.get("file_path")
            rel = relative_to_repo(file_path, root) if isinstance(file_path, str) else None
            docs = [rel] if rel in (CATALOGUE, PLAYBOOK, JINJA_PLAYBOOK) else []
        if docs:
            with locked_state(session_name) as session:
                reads = reads_of(session, actor)
                reads.extend(d for d in docs if d not in reads)
        if is_reviewer(payload):
            with locked_state(branch_name) as branch:
                snapshots = _dict(branch, "review_snapshots")
                if actor not in snapshots:
                    snapshots[actor] = {rel: blob_of_file(root, rel) for rel in _list(branch, "pending")}
        if event != "post-shell":
            return None
        if not has_state(session_name):
            return None
        with locked_state(session_name) as session:
            before = _dict(session, "shell_open").pop(shell_key(payload), None)
            by_tool = dict(_dict(session, "tool_edited"))
            reads = list(reads_of(session, actor))
        if not isinstance(before, dict):
            return None
        changed = shell_changes(root, before, shell_snapshot(root), by_tool)
        if not changed:
            return None
        note_shell_changes(session_name, branch_name, changed)
        return shell_edit_notice(changed, shell_edit_steps(root, changed, reads))

    if event in ("pre-edit", "codex-pre-edit"):
        codex = event == "codex-pre-edit"
        edited = edited_paths(tool_input, root, cwd)
        all_paths = edited + deleted_paths(tool_input, root, cwd)
        refusal = ui_flow().pre_edit_reason(root, all_paths) if all_paths else None
        if refusal is not None:
            return deny(refusal)
        ui_paths = [p for p in edited if is_ui_path(p)]
        if not ui_paths:
            return None
        prune_old_state()
        with locked_state(session_name) as session:
            reads = reads_of(session, actor)
            for rel in ui_paths:
                refused = reading_decision(rel, reads)
                if refused is not None:
                    return refused
            asked = _list(session, "asked")
            new_patterns = [p for p in new_files_in(tool_input, root, cwd) if is_new_pattern_component(p)]
            decision = approval_decision(new_patterns, asked, codex, "creates a new shared pattern")
            if decision is None and STATUS_VOCABULARY in ui_paths:
                decision = approval_decision([STATUS_VOCABULARY], asked, codex, "changes the shared status words")
            if decision is not None and decision["hookSpecificOutput"]["permissionDecision"] == "deny":
                return decision
            session["turn_touched"] = True
            session["ui_edited"] = True
            _dict(session, "tool_edited").update({p: time.time() for p in ui_paths})
        with locked_state(branch_name) as branch:
            pending = _list(branch, "pending")
            pending.extend(p for p in ui_paths if p not in pending)
        return decision

    if event == "subagent-stop":
        if str(payload.get("agent_type", "")).endswith(APP_REVIEWERS):
            ui_flow().count_review_round(root)
        if is_reviewer(payload):
            with locked_state(branch_name) as branch:
                seen = _dict(branch, "review_snapshots").pop(actor, None)
                mark_reviewed(root, branch, seen if isinstance(seen, dict) else None)
                branch["review_ran_at"] = time.time()
        return None

    if event == "stop":
        ui_flow().expect_review_rounds(root)
        if has_state(session_name):
            unfinished = unfinished_shell_changes(root, session_name)
            if unfinished:
                note_shell_changes(session_name, branch_name, unfinished)
        edited_ui = has_state(session_name) and session_edited_ui(session_name)
        held = ui_stop(root, session_name, branch_name, bool(payload.get("stop_hook_active")))
        return held if held is not None else flow_stop(root, branch_name, edited_ui)
    return None


def session_edited_ui(session_name: str) -> bool:
    with locked_state(session_name) as session:
        return bool(session.get("ui_edited"))


def failure(event: str, payload: dict, error: BaseException) -> dict | None:
    message = (
        f"The UI gate failed ({event}): {error!r}. This is a gate error, not a pass: stop, report this message to "
        "the person with the command you ran, and propose a fix of the cause. Do not work around the gate."
    )
    if event in ("pre-edit", "codex-pre-edit"):
        return deny(message)
    if event in ("pre-shell", "prompt"):
        return None
    if event == "pre-agent":
        raw = payload.get("tool_input")
        agent = str(raw.get("subagent_type", "")) if isinstance(raw, dict) else ""
        return deny(message) if agent.endswith(APP_REVIEWERS) else {"systemMessage": message}
    if event == "stop":
        if payload.get("stop_hook_active"):
            return {"systemMessage": message}
        return {"decision": "block", "reason": message}
    return {"systemMessage": message}


def ui_stop(root: Path, session_name: str, branch_name: str, stop_hook_active: bool) -> dict | None:
    if not has_state(session_name):
        return None
    with locked_state(session_name) as session:
        turn_touched = bool(session.get("turn_touched"))
        held_at = session.get("held_at")
        session["turn_touched"] = False
        session["held_at"] = None
    with locked_state(branch_name) as branch:
        if stop_hook_active:
            ran_at = branch.get("review_ran_at")
            if isinstance(held_at, (int, float)) and isinstance(ran_at, (int, float)) and ran_at >= held_at:
                mark_reviewed(root, branch)
            return None
        pending = [p for p in _list(branch, "pending") if isinstance(p, str)]
        if not turn_touched or not pending:
            return None
        changed, new_files = pending_change(root, pending, _dict(branch, "reviewed"))
        if changed == 0 and not new_files:
            branch["pending"] = []
            return None
        decision = stop_decision(turn_touched, pending, stop_hook_active, changed, new_files)
    if decision is not None:
        with locked_state(session_name) as session:
            session["held_at"] = time.time()
    return decision


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        return 0
    payload: dict = {}
    try:
        raw = json.loads(sys.stdin.read() or "{}")
        payload = raw if isinstance(raw, dict) else {}
        decision = handle(argv[1], payload)
    except Exception as error:  # noqa: BLE001
        decision = failure(argv[1], payload, error)
    if decision is not None:
        sys.stdout.write(json.dumps(decision))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
