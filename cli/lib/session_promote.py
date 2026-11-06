from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from cli.lib.session_paths import projects_root
from cli.lib.transcript_redact import redact_text

CURRENT = "current"
MESSAGE_MAX_CHARS = 20_000
MESSAGES_MAX = 2000

_SESSION_ID = re.compile(r"[A-Za-z0-9_\-]{1,150}")
_SESSION_ENV = (("CLAUDE_CODE_SESSION_ID", "claude_code"), ("CODEX_THREAD_ID", "codex"))
_HARNESS_BLOCK = re.compile(r"<(system-reminder|local-command-caveat)>.*?</\1>", re.DOTALL)
_HARNESS_TURN = re.compile(r"^\s*<(command-name|command-message|command-args|local-command-stdout|task-notification)>")


class SessionNotFound(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class LocalSession:
    tool: str
    session_id: str
    path: Path
    messages: list[dict]

    def payload(self) -> dict:
        return {"tool": self.tool, "session_id": self.session_id, "messages": self.messages}


def _codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def _current() -> tuple[str, str]:
    for name, tool in _SESSION_ENV:
        value = os.environ.get(name, "").strip()
        if value:
            return tool, value
    raise SessionNotFound(
        "session_not_detected",
        "No current session. Run this inside Claude Code (CLAUDE_CODE_SESSION_ID) or Codex (CODEX_THREAD_ID), "
        "or pass a session id.",
    )


def _claude_file(session_id: str) -> Path | None:
    root = projects_root()
    if not root.is_dir():
        return None
    found = sorted(root.glob(f"*/{session_id}.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    return found[0] if found else None


def _codex_file(session_id: str) -> Path | None:
    home = _codex_home()
    found: list[Path] = []
    for folder, pattern in (
        ("sessions", f"**/rollout-*{session_id}.jsonl"),
        ("archived_sessions", f"*{session_id}.jsonl"),
    ):
        base = home / folder
        if base.is_dir():
            found.extend(base.glob(pattern))
    found.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return found[0] if found else None


def _locate(session: str) -> tuple[str, str, Path]:
    if session == CURRENT:
        tool, session_id = _current()
    else:
        tool, session_id = "", session
    if not _SESSION_ID.fullmatch(session_id):
        raise SessionNotFound("session_invalid", f"{session_id!r} is not a session id.")
    if tool in ("", "claude_code"):
        path = _claude_file(session_id)
        if path is not None:
            return "claude_code", session_id, path
    if tool in ("", "codex"):
        path = _codex_file(session_id)
        if path is not None:
            return "codex", session_id, path
    raise SessionNotFound(
        "session_transcript_not_found",
        f"No Claude Code or Codex transcript for session {session_id} on this machine.",
    )


def _clean(text: str) -> str:
    text = _HARNESS_BLOCK.sub("", text).strip()
    if not text or _HARNESS_TURN.match(text):
        return ""
    text = redact_text(text)
    if len(text) > MESSAGE_MAX_CHARS:
        text = text[: MESSAGE_MAX_CHARS - 1] + "…"
    return text


def _messages(path: Path) -> list[dict]:
    from services.session_pipeline.lib import conversation_turns, parse_jsonl

    records = [r for r in parse_jsonl(path) if not (isinstance(r, dict) and (r.get("isSidechain") or r.get("isMeta")))]
    merged: list[dict] = []
    for turn in conversation_turns(records):
        role = turn["role"]
        if role not in ("user", "assistant"):
            continue
        text = _clean(turn["text"])
        if not text:
            continue
        if merged and merged[-1]["role"] == role:
            joined = f"{merged[-1]['text']}\n\n{text}"
            merged[-1]["text"] = joined if len(joined) <= MESSAGE_MAX_CHARS else joined[: MESSAGE_MAX_CHARS - 1] + "…"
        else:
            merged.append({"role": role, "text": text})
    return merged[-MESSAGES_MAX:]


def read_session(session: str) -> LocalSession:
    tool, session_id, path = _locate(session.strip() or CURRENT)
    messages = _messages(path)
    if not messages:
        raise SessionNotFound("session_empty", f"Session {session_id} has no user or assistant messages to share.")
    return LocalSession(tool=tool, session_id=session_id, path=path, messages=messages)
