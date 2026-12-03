#!/usr/bin/env python3

from __future__ import annotations

import fnmatch
import importlib.util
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
PR_NEXT_STEP_SCRIPT = os.path.join("scripts", "dev", "pr_next_step.py")
PR_NEXT_STEP_TIMEOUT_SECONDS = 55
PRE_PUSH_GATE_SCRIPT = os.path.join("scripts", "dev", "pre_pr_guards.py")
GATE_REFUSED = 2
PR_COMMAND_PATTERN = r"\b(?:git\s+push|gh\s+pr\s+(?:create|ready|merge))\b"
VENV_PYTHON = os.path.join(".venv", "bin", "python")
RULES_DIR = os.path.join(".claude", "rules")
UI_GATE_SCRIPT = os.path.join("scripts", "dev", "ui_review_gate.py")
AUTH_FAILURE_SCRIPT = os.path.join("scripts", "dev", "auth_failure_hook.py")
FEATURE_SWITCH_SCRIPT = os.path.join("scripts", "dev", "feature_switch_prompt_hook.py")
PROTOTYPE_MODE_SCRIPT = os.path.join("scripts", "dev", "prototype_mode.py")
WEB_TYPECHECK_SCRIPT = os.path.join("scripts", "dev", "web_typecheck.py")
PR_GUARDS_SCRIPT = os.path.join("scripts", "dev", "pre_pr_guards.py")
STATE_DIR = Path(tempfile.gettempdir()) / "agnes-codex-rules"
_EVENTS = ("post-tool-use", "pre-tool-use", "stop", "subagent-stop", "user-prompt-submit")
MAX_FEEDBACK_CHARS = 8000
_MIN_CLIPPED_CHARS = 200
_SEPARATOR = "\n\n"
_TRUNCATED = "\n[output truncated]"


def git_toplevel(cwd: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", cwd, "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False
        )
    except OSError:
        return None
    top = result.stdout.strip()
    return os.path.realpath(top) if result.returncode == 0 and top else None


def paths_from_patch(patch: str, cwd: str, root: str) -> list[str]:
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
    return "\n".join(part.strip() for part in (result.stderr, result.stdout) if part and part.strip())


def _shares(lengths: list[int], room: int) -> list[int]:
    shares = [0] * len(lengths)
    order = sorted(range(len(lengths)), key=lengths.__getitem__)
    left = max(room, 0)
    for position, index in enumerate(order):
        shares[index] = min(lengths[index], left // (len(order) - position))
        left -= shares[index]
    return shares


def _pack(messages: list[str], budget: int, what: str) -> str:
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
    script = os.path.join(root, QUALITY_SCRIPT)
    quality = os.access(script, os.X_OK)
    code = 0
    failures: list[str] = []
    advisories: list[str] = []
    for path in paths_from_patch(_patch_of(payload), _cwd_of(payload, root), root):
        if not quality or not os.path.isfile(path):
            continue
        result = runner(script, path)
        message = _output_of(result)
        if message:
            (failures if result.returncode else advisories).append(message)
        if result.returncode == 2:
            code = 2
        elif result.returncode != 0 and code == 0:
            code = result.returncode
    blocking = _pack(failures, MAX_FEEDBACK_CHARS, "failing files")
    left = MAX_FEEDBACK_CHARS - len(blocking) - (len(_SEPARATOR) if blocking else 0)
    advisory = _pack(advisories, left, "advisory notes")
    return code, _SEPARATOR.join(part for part in (blocking, advisory) if part)


def _python_for(root: str) -> str:
    venv = os.path.join(root, VENV_PYTHON)
    return venv if os.access(venv, os.X_OK) else sys.executable


def pr_next_step_output(payload: dict, root: str) -> str:
    try:
        result = subprocess.run(
            [_python_for(root), os.path.join(root, PR_NEXT_STEP_SCRIPT), "--hook"],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            check=False,
            timeout=PR_NEXT_STEP_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return ""
    if result.returncode == 0:
        return result.stdout
    if not re.search(PR_COMMAND_PATTERN, _patch_of(payload)):
        return ""
    reason = (result.stderr.strip().splitlines() or ["no output"])[-1]
    message = (
        f"pr_next_step could not run ({reason}). It needs Python 3.11 or newer: run {PR_NEXT_STEP_SCRIPT} <N> "
        "with such an interpreter (the repository's .venv/bin/python once the venv is set up) before you wait "
        "on the PR."
    )
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": message}}) + "\n"


def context_of(output: str) -> str | None:
    try:
        found = json.loads(output)["hookSpecificOutput"]["additionalContext"]
    except (ValueError, KeyError, TypeError):
        return None
    return found if isinstance(found, str) else None


def joined_contexts(notice: str, other: str) -> str:
    noticed = context_of(notice)
    if noticed is None:
        return other
    rest = context_of(other)
    text = noticed if rest is None else f"{noticed}\n\n{rest}"
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": text}}) + "\n"


def pre_push_gate(payload: dict, root: str) -> str:
    script = os.path.join(root, PRE_PUSH_GATE_SCRIPT)
    if not os.path.isfile(script):
        return ""
    try:
        result = subprocess.run(
            [_python_for(root), script], input=json.dumps(payload), capture_output=True, text=True, check=False
        )
    except OSError:
        return ""
    message = result.stderr.strip()
    if result.returncode == GATE_REFUSED:
        output = {"permissionDecision": "deny", "permissionDecisionReason": message}
    elif message:
        output = {"additionalContext": message}
    else:
        return ""
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", **output}}) + "\n"


def parse_rule(text: str) -> tuple[list[str], str]:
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
    paths = paths_from_patch(_patch_of(payload), _cwd_of(payload, root), root)
    relative = [os.path.relpath(p, root).replace(os.sep, "/") for p in paths]
    if not relative:
        return None
    session = payload.get("session_id")
    session = _safe(str(session)) if isinstance(session, str) and session else None
    blocks = []
    for stem, globs, body in load_rules(root):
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


def ui_gate_unavailable(event: str, why: str) -> str:
    message = f"The UI gate could not run: {why}. Stop and report it; do not work around the gate."
    decision: dict[str, object] = (
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": message,
            }
        }
        if event == "codex-pre-edit"
        else {"systemMessage": message}
    )
    return json.dumps(decision) + "\n"


def ui_gate(root: str, event: str, payload: dict) -> str:
    spec = importlib.util.spec_from_file_location("ui_review_gate", os.path.join(root, UI_GATE_SCRIPT))
    if spec is None or spec.loader is None:
        return ui_gate_unavailable(event, f"{UI_GATE_SCRIPT} could not be loaded")
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as error:  # noqa: BLE001
        return ui_gate_unavailable(event, f"{UI_GATE_SCRIPT} failed to load: {error!r}")
    try:
        decision = module.handle(event, payload)
    except Exception as error:  # noqa: BLE001
        decision = module.failure(event, payload, error)
    return json.dumps(decision) + "\n" if decision else ""


def web_typecheck_message(root: str, payload: dict) -> str:
    try:
        module = _module(root, WEB_TYPECHECK_SCRIPT, "web_typecheck")
        output = module.stop_output(payload) if module is not None else ""
    except Exception as error:  # noqa: BLE001
        return f"Web typecheck did not run: {WEB_TYPECHECK_SCRIPT} failed to load: {error!r}"
    if module is None:
        return f"Web typecheck did not run: {WEB_TYPECHECK_SCRIPT} could not be loaded"
    return str(json.loads(output).get("systemMessage", "")) if output else ""


def with_web_typecheck(gate_output: str, message: str) -> str:
    if not message:
        return gate_output
    decision = json.loads(gate_output) if gate_output.strip() else {}
    earlier = decision.get("systemMessage")
    decision["systemMessage"] = f"{earlier}\n\n{message}" if earlier else message
    return json.dumps(decision) + "\n"


def _module(root: str, rel: str, name: str):
    spec = importlib.util.spec_from_file_location(name, os.path.join(root, rel))
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _context(root: str, rel: str, name: str, *args: str) -> str | None:
    try:
        module = _module(root, rel, name)
        return module.context_for(*args) if module is not None else None
    except (OSError, ValueError, TypeError, AttributeError, SyntaxError, ImportError):
        return None


def pr_release_gate(root: str, payload: dict) -> str:
    tool_input = payload.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str) or "gh" not in command:
        return ""
    try:
        sys.path.insert(0, os.path.join(root, "scripts", "dev"))
        guards = _module(root, PR_GUARDS_SCRIPT, "pre_pr_guards")
        if guards is None:
            return ui_gate_unavailable("codex-pre-edit", f"{PR_GUARDS_SCRIPT} could not be loaded")
        checkout = Path(guards._git(Path(_cwd_of(payload, root)), "rev-parse", "--show-toplevel").strip())
        refusal = guards.prototype_refusal(command, checkout)
        code, message = (2, refusal) if refusal is not None else guards.ui_flow_check(command, checkout)
    except Exception as error:  # noqa: BLE001
        return ui_gate_unavailable("codex-pre-edit", f"the pull-request checks failed: {error!r}")
    if code != 2:
        return ""
    decision = {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": message,
        }
    }
    return json.dumps(decision) + "\n"


def prompt_contexts(root: str, payload: dict) -> str:
    prompt = payload.get("prompt")
    cwd = _cwd_of(payload, root)
    contexts = [
        _context(root, FEATURE_SWITCH_SCRIPT, "feature_switch_prompt_hook", prompt if isinstance(prompt, str) else ""),
        _context(root, PROTOTYPE_MODE_SCRIPT, "prototype_mode", "prompt", cwd),
    ]
    text = "\n\n".join(c for c in contexts if c)
    if not text:
        return ""
    return json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": text}}) + "\n"


def auth_failure_output(root: str, payload: dict) -> str:
    text = _context(root, AUTH_FAILURE_SCRIPT, "auth_failure_hook", payload)
    if not text:
        return ""
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": text}}) + "\n"


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] not in _EVENTS:
        sys.stderr.write(
            "usage: codex_hook.py post-tool-use|pre-tool-use|stop|subagent-stop|user-prompt-submit < hook-input.json\n"
        )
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
    if argv[1] == "user-prompt-submit":
        ui_gate(root, "prompt", payload)
        sys.stdout.write(prompt_contexts(root, payload))
        return 0
    if argv[1] == "stop":
        sys.stdout.write(with_web_typecheck(ui_gate(root, "stop", payload), web_typecheck_message(root, payload)))
        return 0
    if argv[1] == "subagent-stop":
        sys.stdout.write(ui_gate(root, argv[1], payload))
        return 0
    if argv[1] == "post-tool-use" and payload.get("tool_name") == "Bash":
        noticed = ui_gate(root, "post-shell", payload)
        others = joined_contexts(noticed, pr_next_step_output(payload, root))
        sys.stdout.write(joined_contexts(auth_failure_output(root, payload), others))
        return 0
    if argv[1] == "post-tool-use":
        code, message = post_tool_use(payload, root)
        if message and code == 0:
            advisory = {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": message}}
            sys.stdout.write(json.dumps(advisory) + "\n")
        elif message:
            sys.stderr.write(message + "\n")
        return code
    if payload.get("tool_name") == "Bash":
        ui_gate(root, "pre-shell", payload)
        sys.stdout.write(pr_release_gate(root, payload) or pre_push_gate(payload, root))
        return 0
    denied = ui_gate(root, "codex-pre-edit", payload)
    if denied:
        sys.stdout.write(denied)
        return 0
    output = pre_tool_use(payload, root)
    if output:
        sys.stdout.write(output + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
