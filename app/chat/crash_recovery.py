from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from app.chat.message_parts import STATE_INPUT_AVAILABLE, STATE_OUTPUT_ERROR

CRASH_REASON = "subprocess_crashed"
RESTART_REASON = "server_restarting"

_MAX_LISTED_CALLS = 40
_ARGS_PREVIEW_CHARS = 160
_ARG_KEYS = ("command", "file_path", "path", "url", "pattern", "query", "description", "prompt")


def is_crash_row(message: Any) -> bool:
    if getattr(message, "role", None) != "assistant":
        return False
    calls = getattr(message, "tool_calls", None)
    if not isinstance(calls, list):
        return False
    return any(
        isinstance(c, dict) and c.get("interrupted") and c.get("reason") in (CRASH_REASON, RESTART_REASON)
        for c in calls
    )


def _args_preview(args: Any) -> str:
    text = ""
    if isinstance(args, dict):
        for key in _ARG_KEYS:
            value = args.get(key)
            if isinstance(value, str) and value.strip():
                text = value
                break
        else:
            text = json.dumps(args, ensure_ascii=False, default=str) if args else ""
    elif args:
        text = str(args)
    text = " ".join(text.split())
    if len(text) > _ARGS_PREVIEW_CHARS:
        text = text[: _ARGS_PREVIEW_CHARS - 1] + "…"
    return text


def _outcome(part: dict[str, Any]) -> str:
    if part.get("state") == STATE_INPUT_AVAILABLE:
        return "did not finish"
    if part.get("state") == STATE_OUTPUT_ERROR or part.get("is_error"):
        return "failed"
    return "finished"


def _call_line(part: dict[str, Any]) -> str:
    preview = _args_preview(part.get("args"))
    line = f"- {part.get('tool')} ({_outcome(part)})"
    return f"{line}: {preview}" if preview else line


def continuation_note(crashed_rows: Sequence[Any]) -> str:
    calls = [
        part
        for row in crashed_rows
        for part in (getattr(row, "parts", None) or [])
        if isinstance(part, dict) and part.get("type") == "tool" and part.get("tool")
    ]
    if not calls and not any(str(getattr(row, "content", "") or "").strip() for row in crashed_rows):
        return ""
    restarts = len(crashed_rows)
    times = "once" if restarts == 1 else f"{restarts} times"
    lines = [
        (
            f"The sandbox running this request stopped before the request was finished and has been restarted "
            f"{times}. The request is repeated below, but part of it may already be done."
        ),
        (
            "Files you wrote in the workspace are kept. Software you installed and anything outside the "
            "workspace may be gone."
        ),
    ]
    if calls:
        lines.append("Tool calls already made for this request, oldest first:")
        skipped = len(calls) - _MAX_LISTED_CALLS
        if skipped > 0:
            lines.append(f"- …{skipped} earlier calls not listed")
            calls = calls[skipped:]
        lines.extend(_call_line(part) for part in calls)
        lines.append(
            "Continue from where the work stopped. Do not redo work that already finished: "
            "check its result in the workspace instead."
        )
    else:
        lines.append("No tool call had been made for this request before the restart.")
    lines.append("")
    lines.append("Request:")
    return "\n".join(lines)
