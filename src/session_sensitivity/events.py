from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.session_telemetry.clients import STORED_CLIENTS
from src.store_guardrails.static_scan import KEY_CHAR, SECRET_PATTERNS, key_start

STORE_CLIENTS = STORED_CLIENTS
CHAT_SURFACE_ORIGINS = {
    "web": "web_chat",
    "slack_dm": "slack",
    "slack_thread": "slack",
    "teams_dm": "teams",
    "teams_thread": "teams",
    "api": "api",
}
SUMMARY_PREFIX = "This session is being continued"
SECRET_PLACEHOLDER = "<secret>"
# Event hashes stay on this mask, main's before the secrets category: stored coverage was hashed with it.
_HASH_MASK = re.compile(
    r"sk-[A-Za-z0-9_\-]{12,}"
    r"|eyJ[A-Za-z0-9_\-]{5,}\.eyJ[A-Za-z0-9_\-]{5,}\.[A-Za-z0-9_\-]+"
    r"|ghp_[A-Za-z0-9]{20,}"
    r"|xox[abprs]-[A-Za-z0-9\-]{10,}"
)
# The scanner's key shapes plus wider session ones; only these count as a secret.
# key_start keeps a word such as task-management-service from counting; the
# trailing key characters take the rest of a key glued to another.
_SECRET = re.compile(
    "(?:"
    + "|".join(
        [
            r"sk-" + key_start(3) + KEY_CHAR + r"{12,}",
            r"eyJ" + key_start(3) + KEY_CHAR + r"{5,}\.eyJ" + KEY_CHAR + r"{5,}\." + KEY_CHAR + "+",
            r"ghp_" + key_start(4) + r"[A-Za-z0-9]{20,}",
            r"xox[abprs]-" + key_start(5) + KEY_CHAR + r"{10,}",
            *(regex.pattern for regex in SECRET_PATTERNS),
        ]
    )
    + ")"
    + KEY_CHAR
    + "*"
)
_PEM = next(regex.pattern for regex in SECRET_PATTERNS if regex.pattern.startswith("-----BEGIN "))


# Tails main's mask leaves of a key it cut: key characters, a JWT's payload and
# signature after a header taken by a glued key, a private key header's rest.
# They follow only the marker main's mask wrote in this call, never one typed in the text.
def _sent_mask(marker: str) -> re.Pattern[str]:
    return re.compile(
        _SECRET.pattern
        + "|"
        + re.escape(marker)
        + KEY_CHAR
        + r"*\.eyJ"
        + KEY_CHAR
        + r"{5,}\."
        + KEY_CHAR
        + "+|"
        + re.escape(marker)
        + KEY_CHAR
        + "+|"
        + re.escape(marker)
        + _PEM.removeprefix("-----BEGIN")
    )


# Single private-use code points: a constant-size marker, one is picked that the text does not hold.
_MARKERS = tuple(chr(code) for code in range(0xE000, 0xE008))
_SENT_MASKS = {marker: _sent_mask(marker) for marker in _MARKERS}


_INJECTED = re.compile(
    r"<(system-reminder|user-prompt-submit-hook|local-command-caveat)>.*?</\1>",
    re.DOTALL,
)
_KIND_ROLE = {
    "prompt": "user",
    "response": "assistant",
    "thinking": "thinking",
    "tool_call": "tool_call",
    "tool_result": "tool_result",
}


@dataclass(frozen=True)
class SessionEvent:
    key: str
    role: str
    text: str
    at: datetime | None
    sha256: str
    has_secret: bool = False


def _masked(text: str) -> tuple[str, str]:
    """Return the text main's mask hashes and the text sent to the provider."""
    marker = next((marker for marker in _MARKERS if marker not in text), None)
    hashed = None
    if marker is None:
        # The text holds every marker: the sent text gets a space for the first one, so every mask rule still runs.
        marker = _MARKERS[0]
        hashed = _HASH_MASK.sub(SECRET_PLACEHOLDER, text)
        text = text.replace(marker, " ")
    cut = _HASH_MASK.sub(marker, text)
    sent = _SENT_MASKS[marker].sub(SECRET_PLACEHOLDER, cut).replace(marker, SECRET_PLACEHOLDER)
    return (cut.replace(marker, SECRET_PLACEHOLDER) if hashed is None else hashed), sent


def mask_secrets(text: str) -> str:
    return _masked(text)[1]


def _event(key: str, role: str, text: str, at: datetime | None) -> SessionEvent | None:
    if role in ("user", "assistant", "summary"):
        text = _INJECTED.sub("", text).strip()
    if not text.strip():
        return None
    if role == "user" and text.startswith(SUMMARY_PREFIX):
        role = "summary"
    hashed, sent = _masked(text)
    sha256 = hashlib.sha256(f"{role}\n{hashed}".encode()).hexdigest()
    return SessionEvent(key, role, sent, at, sha256, _SECRET.search(text) is not None)


def _tool_call_text(tool_name: str | None, content: str | None, attrs: dict) -> str:
    raw = content
    if not raw and attrs.get("command") is not None:
        raw = json.dumps({"command": attrs["command"]})
    name = tool_name or "tool"
    return f"{name} {raw}" if raw else name


def _store_session(thread_id: str, user_id: str | None) -> dict | None:
    from src.repositories import RequiresPostgresBackend, client_sessions_repo

    try:
        repo = client_sessions_repo()
        for client in STORE_CLIENTS:
            row = repo.find(client, thread_id)
            if row is not None and (user_id is None or str(row.get("owner_user_id") or "") == str(user_id)):
                return row
    except RequiresPostgresBackend:
        return None
    return None


def has_store_session(thread_id: str, user_id: str | None) -> bool:
    return _store_session(thread_id, user_id) is not None


def _chat_origin(chat_id: str) -> str | None:
    from src.agent_runs import UNATTENDED_TRIGGER_KINDS
    from src.repositories import agent_runs_repo, chat_session_repo

    if agent_runs_repo().session_ids_for_trigger_kinds([chat_id], tuple(sorted(UNATTENDED_TRIGGER_KINDS))):
        return "agent_run"
    session = chat_session_repo().get_session(chat_id)
    surface = getattr(session, "surface", None)
    return CHAT_SURFACE_ORIGINS.get(str(getattr(surface, "value", surface)))


def content_origin(source: str, thread_id: str, user_id: str | None) -> str | None:
    try:
        if source == "chat":
            return _chat_origin(thread_id)
        client = (_store_session(thread_id, user_id) or {}).get("client")
    except Exception:
        return None
    return client if client in STORE_CLIENTS else None


def checked_prefix(events: Sequence[SessionEvent], stored: object) -> int:
    pairs = stored if isinstance(stored, list) else []
    matched = 0
    for event, pair in zip(events, pairs, strict=False):
        if not isinstance(pair, (list, tuple)) or len(pair) != 2 or (event.key, event.sha256) != tuple(pair):
            break
        matched += 1
    return matched


def _row_event(row: Mapping[str, Any]) -> SessionEvent | None:
    role = _KIND_ROLE.get(row["kind"])
    if role is None:
        return None
    if role == "tool_call":
        text = _tool_call_text(row.get("tool_name"), row.get("content"), row.get("attrs") or {})
    else:
        text = row.get("content") or ""
    return _event(row["event_key"], role, text, row.get("occurred_at"))


def _store_events(session: dict) -> list[SessionEvent]:
    from src.repositories import client_sessions_repo

    events = (_row_event(row) for row in client_sessions_repo().events(session["id"]))
    return [event for event in events if event is not None]


def _uploaded_files(thread_id: str, user_id: str | None) -> list[Path]:
    if user_id is None:
        return []
    from src.repositories import usage_repo
    from src.session_purge import session_roots

    paths: list[Path] = []
    for key in usage_repo().session_files_for_owner(thread_id, user_id):
        parts = key.split("/")
        if len(parts) != 2 or any(part in ("", ".", "..") for part in parts):
            continue
        for root in session_roots():
            candidate = root.joinpath(*parts).resolve()
            if root in candidate.parents and candidate.is_file():
                paths.append(candidate)
                break
    return paths


def _raw_lines(paths: list[Path]) -> list[str]:
    lines: list[str] = []
    for path in paths:
        with path.open(encoding="utf-8", errors="replace") as handle:
            lines.extend(mask_secrets(line.rstrip("\n")) for line in handle if line.strip())
    return lines


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _result_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            block["text"] for block in content if isinstance(block, dict) and isinstance(block.get("text"), str)
        )
    return ""


def _block_event(key: str, kind: str, block: dict, at: datetime | None) -> SessionEvent | None:
    block_type = block.get("type")
    if block_type == "text" and isinstance(block.get("text"), str):
        return _event(key, kind, block["text"], at)
    if block_type == "thinking" and isinstance(block.get("thinking"), str):
        return _event(key, "thinking", block["thinking"], at)
    if block_type == "tool_use":
        raw = json.dumps(block.get("input"), ensure_ascii=False) if block.get("input") is not None else ""
        return _event(key, "tool_call", f"{block.get('name') or 'tool'} {raw}".strip(), at)
    if block_type == "tool_result":
        return _event(key, "tool_result", _result_text(block.get("content")), at)
    return None


def _record_events(records: Sequence[Any], name: str) -> list[tuple[int, SessionEvent]]:
    out: list[tuple[int, SessionEvent]] = []
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            continue
        kind = record.get("type")
        if kind not in ("user", "assistant") or record.get("isMeta"):
            continue
        message = record.get("message")
        content = message.get("content") if isinstance(message, dict) else record.get("content")
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content
        if not isinstance(blocks, list):
            continue
        at = _parse_time(record.get("timestamp"))
        uuid = str(record.get("uuid") or f"{name}-{index}")
        for position, block in enumerate(blocks):
            if isinstance(block, str):
                block = {"type": "text", "text": block}
            if not isinstance(block, dict):
                continue
            event = _block_event(f"f:{uuid}:{position}", kind, block, at)
            if event is not None:
                out.append((index, event))
    return out


def _file_events(paths: list[Path]) -> list[SessionEvent]:
    from services.session_pipeline.lib import parse_jsonl

    return [event for path in paths for _, event in _record_events(parse_jsonl(path), path.name)]


def served_events(turns: Sequence[Any], *, store_backed: bool, name: str = "") -> list[tuple[int, SessionEvent]] | None:
    if not store_backed:
        return _record_events(turns, name)
    from src.session_telemetry.transcript import events_from_transcript

    client, _, rows = events_from_transcript(list(turns))
    if client != "claude_code":
        return None
    out = []
    for row in rows:
        event = _row_event(row.__dict__)
        if event is not None:
            out.append((row.seq, event))
    return out


def _chat_result_text(result: object) -> str:
    if result is None:
        return ""
    if isinstance(result, str):
        return result
    if not isinstance(result, list):
        return json.dumps(result, ensure_ascii=False, default=str)
    pieces = []
    for item in result:
        if isinstance(item, dict) and isinstance(item.get("text"), str):
            pieces.append(item["text"])
        elif isinstance(item, str):
            pieces.append(item)
        elif not (isinstance(item, dict) and item.get("type") == "image"):
            pieces.append(json.dumps(item, ensure_ascii=False, default=str))
    return "\n".join(pieces)


def _chat_tool_call(name: object, args: object) -> dict:
    return {"type": "tool_use", "name": name if isinstance(name, str) and name else "tool", "input": args or {}}


def _chat_part_events(key: str, kind: str, part: dict, at: datetime | None) -> list[SessionEvent | None]:
    part_type = part.get("type")
    if part_type == "text" and isinstance(part.get("text"), str):
        return [_block_event(key, kind, part, at)]
    if part_type in ("thinking", "reasoning"):
        text = part.get("thinking") if isinstance(part.get("thinking"), str) else part.get("text")
        return [_event(key, "thinking", text, at)] if isinstance(text, str) else []
    if part_type != "tool":
        return []
    call = _block_event(key, "tool_call", _chat_tool_call(part.get("tool"), part.get("args")), at)
    if part.get("state") == "input-available":
        return [call]
    return [call, _event(f"{key}:result", "tool_result", _chat_result_text(part.get("result")), at)]


def _chat_message_events(message: Any) -> list[SessionEvent]:
    kind = "assistant" if message.role == "assistant" else "user"
    created = message.created_at
    at = created if created is None or created.tzinfo else created.replace(tzinfo=UTC)
    prefix = f"c:{message.id}"
    found: list[SessionEvent | None] = []
    if isinstance(message.parts, list) and message.parts:
        for index, part in enumerate(message.parts):
            if isinstance(part, dict):
                found.extend(_chat_part_events(f"{prefix}:{index}", kind, part, at))
    else:
        found.append(_event(f"{prefix}:0", kind, message.content or "", at))
        for index, call in enumerate(message.tool_calls or [], start=1):
            if isinstance(call, dict) and call.get("tool"):
                found.append(
                    _block_event(f"{prefix}:{index}", kind, _chat_tool_call(call["tool"], call.get("args")), at)
                )
    return [event for event in found if event is not None]


def chat_messages(chat_id: str) -> list[Any]:
    from app.chat.session_export import _list_all_chat_messages
    from src.repositories import chat_message_repo

    return _list_all_chat_messages(chat_id, chat_message_repo())


def chat_message_events(messages: Sequence[Any]) -> list[SessionEvent]:
    return [event for message in messages for event in _chat_message_events(message)]


def chat_events(chat_id: str) -> tuple[list[SessionEvent], list[str]]:
    return chat_message_events(chat_messages(chat_id)), []


def session_events(thread_id: str, user_id: str | None) -> tuple[list[SessionEvent], list[str]]:
    paths = _uploaded_files(thread_id, user_id)
    session = _store_session(thread_id, user_id)
    if session is not None:
        return _store_events(session), _raw_lines(paths)
    if not paths:
        return [], []
    return _file_events(paths), _raw_lines(paths)
