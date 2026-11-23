from __future__ import annotations

import dataclasses
import json
from collections.abc import Mapping, Sequence
from datetime import UTC
from typing import Any

from src.session_sensitivity.events import (
    SessionEvent,
    _block_event,
    _chat_part_events,
    _chat_tool_call,
    _event,
    _parse_time,
    _row_event,
)

PLACEHOLDER = "[not shown: this part was not checked for sensitive content]"
RATED_BLOCKS = ("text", "thinking", "tool_use", "tool_result")
_LINE_KEYS = (
    "type",
    "uuid",
    "parentUuid",
    "sessionId",
    "timestamp",
    "isSidechain",
    "isMeta",
    "cwd",
    "gitBranch",
    "version",
    "requestId",
    "promptId",
    "agent",
    "client",
)
_MESSAGE_KEYS = ("id", "role", "model", "usage", "stop_reason")
Allowed = frozenset[tuple[str, str]]
Projection = tuple[list[dict], str | None, bool]


def placeholder() -> dict:
    return {"type": "text", "text": PLACEHOLDER}


def _tool_input(name: str, text: str) -> Any:
    raw = text[len(name) :].strip() if name and text.startswith(name) else text
    try:
        value = json.loads(raw)
    except ValueError:
        return {"text": raw}
    return value if isinstance(value, dict) else {"value": value}


def _served_block(event: SessionEvent, ident: Any, name: Any, is_error: Any) -> dict:
    if event.role == "thinking":
        return {"type": "thinking", "thinking": event.text}
    if event.role == "tool_call":
        tool = str(name or "tool")
        return {"type": "tool_use", "id": ident, "name": tool, "input": _tool_input(tool, event.text)}
    if event.role == "tool_result":
        return {"type": "tool_result", "tool_use_id": ident, "is_error": bool(is_error), "content": event.text}
    return {"type": "text", "text": event.text}


def _line(turn: Mapping[str, Any], blocks: list[dict]) -> dict:
    line = {key: turn[key] for key in _LINE_KEYS if key in turn}
    message = turn.get("message") if isinstance(turn.get("message"), dict) else {}
    kept = {key: message[key] for key in _MESSAGE_KEYS if key in message}
    kept["role"] = message.get("role") or turn.get("type")
    kept["content"] = blocks
    line["message"] = kept
    return line


def _content(turn: Mapping[str, Any]) -> Any:
    message = turn.get("message")
    return message.get("content") if isinstance(message, dict) else turn.get("content")


def _file_projection(turns: Sequence[Any], allowed: Allowed, name: str) -> Projection:
    lines: list[dict] = []
    last: str | None = None
    for index, turn in enumerate(turns):
        if not isinstance(turn, dict) or turn.get("type") not in ("user", "assistant"):
            continue
        content = _content(turn)
        blocks = [content] if isinstance(content, str) else content if isinstance(content, list) else []
        uuid = str(turn.get("uuid") or f"{name}-{index}")
        at = _parse_time(turn.get("timestamp"))
        served: list[dict] = []
        line_last = None
        for position, block in enumerate(blocks):
            block = {"type": "text", "text": block} if isinstance(block, str) else block
            event = (
                _block_event(f"f:{uuid}:{position}", turn["type"], block, at)
                if isinstance(block, dict) and not turn.get("isMeta")
                else None
            )
            if event is None:
                served.append(placeholder())
                continue
            if (event.key, event.sha256) not in allowed:
                return lines, last, True
            served.append(
                _served_block(
                    event, block.get("id") or block.get("tool_use_id"), block.get("name"), block.get("is_error")
                )
            )
            line_last = event.key
        if not blocks and content not in (None, "", []):
            served.append(placeholder())
        lines.append(_line(turn, served))
        last = line_last or last
    return lines, last, False


def _store_projection(turns: Sequence[Any], allowed: Allowed) -> Projection | None:
    from src.session_telemetry.transcript import events_from_transcript

    client, _, rows = events_from_transcript(list(turns))
    if client != "claude_code":
        return None
    by_seq: dict[int, list[Any]] = {}
    for row in rows:
        by_seq.setdefault(row.seq, []).append(row)
    answered = set()
    for row in rows:
        if row.kind == "response" and isinstance(turns[row.seq], dict):
            message = turns[row.seq].get("message")
            if isinstance(message, dict) and message.get("id"):
                answered.add(message["id"])
    lines: list[dict] = []
    last: str | None = None
    for index, turn in enumerate(turns):
        if not isinstance(turn, dict) or turn.get("type") not in ("user", "assistant"):
            continue
        served: list[dict] = []
        line_last = None
        texts = False
        for row in by_seq.get(index, []):
            event = _row_event(row.__dict__)
            if event is None:
                continue
            if (event.key, event.sha256) not in allowed:
                return lines, last, True
            served.append(_served_block(event, row.ref, row.tool_name, row.is_error))
            texts = texts or event.role in ("user", "assistant", "summary")
            line_last = event.key
        content = _content(turn)
        blocks = content if isinstance(content, list) else []
        message = turn.get("message") if isinstance(turn.get("message"), dict) else {}
        has_text = (isinstance(content, str) and content.strip() != "") or any(
            isinstance(block, str) or (isinstance(block, dict) and block.get("type") == "text") for block in blocks
        )
        unrated_block = any(
            not isinstance(block, (dict, str)) or (isinstance(block, dict) and block.get("type") not in RATED_BLOCKS)
            for block in blocks
        )
        if (
            unrated_block
            or (has_text and not texts and message.get("id") not in answered)
            or (content not in (None, "", []) and not served)
        ):
            served.append(placeholder())
        lines.append(_line(turn, served))
        last = line_last or last
    return lines, last, False


def project_turns(turns: Sequence[Any], allowed: Allowed, *, store_backed: bool, name: str = "") -> Projection | None:
    if store_backed:
        return _store_projection(turns, allowed)
    return _file_projection(turns, allowed, name)


def project_store_rows(rows: Sequence[Mapping[str, Any]], allowed: Allowed) -> tuple[list[dict], str | None, bool]:
    out: list[dict] = []
    last: str | None = None
    for row in rows:
        attrs = {key: value for key, value in (row.get("attrs") or {}).items() if key in ("cwd", "message_id")}
        if row["kind"] == "usage":
            out.append({**row, "content": None, "attrs": attrs})
            continue
        if row["kind"] not in ("prompt", "response", "thinking", "tool_call", "tool_result"):
            continue
        event = _row_event(row)
        if event is None:
            out.append({**row, "content": PLACEHOLDER, "attrs": attrs})
            continue
        if (event.key, event.sha256) not in allowed:
            return out, last, True
        content = event.text
        if row["kind"] == "tool_call":
            content = json.dumps(_tool_input(str(row.get("tool_name") or "tool"), event.text))
        out.append({**row, "content": content, "attrs": attrs})
        last = event.key
    return out, last, False


def _served_part(part: dict, events: list[SessionEvent]) -> dict:
    part_type = part.get("type")
    if part_type == "tool":
        name = str(part.get("tool") or "tool")
        served = {"type": "tool", "tool": name, "args": _tool_input(name, events[0].text), "state": part.get("state")}
        for key in ("tool_use_id", "is_error"):
            if key in part:
                served[key] = part[key]
        if len(events) > 1:
            served["result"] = events[1].text
        return served
    if part_type in ("thinking", "reasoning"):
        return {"type": part_type, "thinking" if part_type == "thinking" else "text": events[0].text}
    return {"type": "text", "text": events[0].text}


def _empty_text(part: object) -> bool:
    return isinstance(part, dict) and part.get("type") == "text" and not str(part.get("text") or "").strip()


def _chat_parts(message: Any, kind: str, at: Any, allowed: Allowed) -> tuple[list[dict], str | None, bool]:
    served: list[dict] = []
    last = None
    for index, part in enumerate(message.parts):
        found = (
            [e for e in _chat_part_events(f"c:{message.id}:{index}", kind, part, at) if e is not None]
            if isinstance(part, dict)
            else []
        )
        if not found:
            if not _empty_text(part):
                served.append(placeholder())
            continue
        if any((event.key, event.sha256) not in allowed for event in found):
            return served, last, True
        served.append(_served_part(part, found))
        last = found[-1].key
    return served, last, False


def _chat_legacy(message: Any, kind: str, at: Any, allowed: Allowed) -> tuple[str, list[dict], str | None, bool]:
    content = message.content or ""
    text = ""
    last = None
    event = _event(f"c:{message.id}:0", kind, content, at)
    if event is not None:
        if (event.key, event.sha256) not in allowed:
            return "", [], None, True
        text, last = event.text, event.key
    elif content.strip():
        text = PLACEHOLDER
    calls: list[dict] = []
    for index, call in enumerate(message.tool_calls or [], start=1):
        if not isinstance(call, dict) or not call.get("tool"):
            continue
        found = _block_event(f"c:{message.id}:{index}", kind, _chat_tool_call(call["tool"], call.get("args")), at)
        if found is None:
            continue
        if (found.key, found.sha256) not in allowed:
            return text, calls, last, True
        name = str(call["tool"])
        calls.append({"tool": name, "args": _tool_input(name, found.text)})
        last = found.key
    return text, calls, last, False


def project_chat_messages(messages: Sequence[Any], allowed: Allowed) -> Projection:
    out: list[Any] = []
    last: str | None = None
    for message in messages:
        kind = "assistant" if message.role == "assistant" else "user"
        created = message.created_at
        at = created if created is None or created.tzinfo else created.replace(tzinfo=UTC)
        if isinstance(message.parts, list) and message.parts:
            parts, message_last, cut = _chat_parts(message, kind, at, allowed)
            if cut:
                return out, last, True
            texts = [str(part.get("text")) for part in parts if part.get("type") == "text"]
            calls = [{"tool": part["tool"], "args": part["args"]} for part in parts if part.get("type") == "tool"]
            out.append(dataclasses.replace(message, content="\n\n".join(texts), parts=parts, tool_calls=calls or None))
        else:
            text, calls, message_last, cut = _chat_legacy(message, kind, at, allowed)
            if cut:
                return out, last, True
            out.append(dataclasses.replace(message, content=text, parts=None, tool_calls=calls or None))
        last = message_last or last
    return out, last, False
