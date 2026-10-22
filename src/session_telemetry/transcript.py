from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from typing import Any

from services.session_pipeline.codex_rollout import convert, is_codex_rollout
from src.session_telemetry.events import SessionEvent, as_count, as_id, as_text, make_event, parse_time, usage_key

_COMMAND = re.compile(r"<command-name>/([A-Za-z][\w:-]*)</command-name>")
_MAX_RESULT = 1024 * 1024
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _text(content: Any) -> str | None:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [
            b.get("text")
            for b in content
            if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)
        ]
        return "\n".join(parts) if parts else None
    return None


def _result_text(content: Any) -> str:
    text = content if isinstance(content, str) else (_text(content) or json.dumps(content))
    return text.encode()[:_MAX_RESULT].decode(errors="ignore")


def _digest(seq: int, at: datetime, sid: str) -> str:
    material = "|".join([str(seq), at.isoformat(), sid])
    return hashlib.sha256(material.encode()).hexdigest()[:32]


def _hash_key(prefix: str, seq: int, at: datetime, sid: str) -> str:
    return f"{prefix}:h:{_digest(seq, at, sid)}"


def _message_id(message: Any) -> str | None:
    if not isinstance(message, dict):
        return None
    value = message.get("id")
    return value if isinstance(value, str) and value else None


def events_from_transcript(lines: list[Any], *, client: str | None = None) -> tuple[str, str, list[SessionEvent]]:
    if client is None:
        client = "claude_code"
        first = next((line for line in lines if isinstance(line, dict)), None)
        if is_codex_rollout(first):
            lines, client = convert(lines), "codex"
    records = [(seq, line) for seq, line in enumerate(lines) if isinstance(line, dict)]
    sid = next((value for _, line in records if (value := as_id(line.get("sessionId")))), "")
    if not sid:
        return client, "", []
    events: dict[str, SessionEvent] = {}
    usage_messages: set[str] = set()
    last_uuid: dict[str, str] = {}
    for _, line in records:
        message_id = _message_id(line.get("message"))
        line_uuid = as_id(line.get("uuid"))
        if line.get("type") == "assistant" and message_id and line_uuid:
            last_uuid[message_id] = line_uuid
    answers: dict[str, dict[str, Any]] = {}
    thinking_index: dict[str, int] = {}

    def add(key: str, kind: str, at: datetime, seq: int, *, cwd: str | None, **fields: Any) -> None:
        if key not in events:
            if cwd:
                fields["attrs"] = {**fields.get("attrs", {}), "cwd": cwd}
            events[key] = make_event(client, sid, key, kind, at, seq=seq, **fields)

    for seq, line in records:
        kind = line.get("type")
        if kind not in ("user", "assistant"):
            continue
        at = parse_time(line.get("timestamp")) or _EPOCH
        cwd = as_id(line.get("cwd"))
        message = line.get("message") if isinstance(line.get("message"), dict) else {}
        content = message.get("content")
        uuid = as_id(line.get("uuid"))
        request_id = as_id(line.get("requestId"))
        if kind == "user":
            for block in content if isinstance(content, list) else []:
                tool_id = as_id(block.get("tool_use_id")) if isinstance(block, dict) else None
                if tool_id and block.get("type") == "tool_result":
                    add(
                        f"r:{tool_id}",
                        "tool_result",
                        at,
                        seq,
                        cwd=cwd,
                        ref=tool_id,
                        content=_result_text(block.get("content")),
                        is_error=bool(block.get("is_error")),
                    )
            text = _text(content)
            if text is not None and not line.get("isMeta"):
                command = _COMMAND.search(text)
                ident = as_id(line.get("promptId")) or uuid
                add(
                    f"p:{ident}" if ident else _hash_key("p", seq, at, sid),
                    "prompt",
                    at,
                    seq,
                    cwd=cwd,
                    content=text,
                    attrs={"command_name": command.group(1)} if command else {},
                )
            continue
        model = as_id(message.get("model"))
        usage = message.get("usage")
        message_id = _message_id(message)
        if isinstance(usage, dict) and usage and not (message_id and message_id in usage_messages):
            counts = (
                as_count(usage.get("input_tokens")),
                as_count(usage.get("output_tokens")),
                as_count(usage.get("cache_read_input_tokens")),
                as_count(usage.get("cache_creation_input_tokens")),
            )
            request = request_id or message_id or (uuid if client == "codex" else None)
            if message_id:
                usage_messages.add(message_id)
            add(
                usage_key(request, model, counts, at),
                "usage",
                at,
                seq,
                cwd=cwd,
                model=model,
                input_tokens=counts[0],
                output_tokens=counts[1],
                cache_read_tokens=counts[2],
                cache_write_tokens=counts[3],
                ref=request_id,
                attrs={"message_id": message_id} if message_id else {},
            )
        base = last_uuid.get(message_id) if message_id else None
        base = base or uuid or f"h:{_digest(seq, at, sid)}"
        if message_id:
            answer = answers.setdefault(
                message_id,
                {"base": base, "seq": seq, "at": at, "cwd": cwd, "model": model, "ref": request_id, "texts": []},
            )
        for i, block in enumerate(content if isinstance(content, list) else []):
            if not isinstance(block, dict):
                continue
            suffix = f":{i}" if i else ""
            if block.get("type") == "text" and message_id:
                if isinstance(block.get("text"), str):
                    answer["texts"].append(block["text"])
            elif block.get("type") == "text":
                add(
                    f"m:{base}{suffix}",
                    "response",
                    at,
                    seq,
                    cwd=cwd,
                    content=as_text(block.get("text")),
                    model=model,
                    ref=request_id,
                )
            elif block.get("type") == "thinking":
                n = thinking_index.get(message_id, 0) if message_id else i
                if message_id:
                    thinking_index[message_id] = n + 1
                add(f"m:{base}:t{n}", "thinking", at, seq, cwd=cwd, content=as_text(block.get("thinking")), model=model)
            elif block.get("type") == "tool_use" and as_id(block.get("id")):
                call_id = as_id(block.get("id"))
                add(
                    f"t:{call_id}",
                    "tool_call",
                    at,
                    seq,
                    cwd=cwd,
                    tool_name=as_id(block.get("name")),
                    ref=call_id,
                    content=json.dumps(block.get("input")),
                )
    for answer in answers.values():
        add(
            f"m:{answer['base']}",
            "response",
            answer["at"],
            answer["seq"],
            cwd=answer["cwd"],
            content="\n".join(answer["texts"]),
            model=answer["model"],
            ref=answer["ref"],
        )
    return client, sid, list(events.values())
